"""Карт-бои: ищем бой, пропускаем, читаем итоги.

Если не удалось провести заданное число боёв — бот возвращается
на главную и запускает новый круг, пока не добьёт порог.
"""

import json
import random
import re
import time
from collections import Counter
from datetime import datetime

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from common import (BATTLE_URL, HOME_URL, goto, human_click, log, open_page,
                     retry_pause, user_path)
from config import CFG as cfg, PROJECT_DIR

MAX_RETRIES = cfg.battles.max_retries
RETRY_PAUSE = (cfg.battles.retry_pause_min, cfg.battles.retry_pause_max)
BATTLE_STEP_PAUSE = (cfg.battles.step_pause_min, cfg.battles.step_pause_max)
RETURN_WAIT = (cfg.battles.return_wait_min, cfg.battles.return_wait_max)
ROUND_PAUSE = (cfg.battles.round_pause_min, cfg.battles.round_pause_max)
RETRY_ROUNDS = cfg.battles.retry_rounds
MAX_ROUNDS = cfg.battles.max_rounds

BATTLE_JOURNAL = PROJECT_DIR / "battle_results.jsonl"


def _journal():
    return user_path("battle_results.jsonl")


def click_and_verify(page, locator, description, verify=None):
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            locator.wait_for(state="visible", timeout=10000)

            if not locator.is_enabled():
                print(f"{description}: кнопка недоступна.")
                retry_pause()
                continue

            time.sleep(random.uniform(*BATTLE_STEP_PAUSE))
            human_click(locator)

            if verify is None:
                print(f"{description}: нажато.")
                return True

            verify.wait_for(state="visible", timeout=10000)
            print(f"{description}: подтверждено.")
            return True

        except PlaywrightTimeoutError:
            print(
                f"{description}: не подтверждено "
                f"(попытка {attempt}/{MAX_RETRIES})."
            )
        except Exception as e:
            print(f"{description}: ошибка: {e}")

        retry_pause()

    return False

BATTLE_PANEL_JS = """
() => {
    const link = document.querySelector("a.battle-finish-panel__link");
    let el = link;
    for (let i = 0; i < 10 && el; i++) {
        const t = el.innerText || '';
        if (/рейтинг/i.test(t)) return t;
        el = el.parentElement;
    }
    return document.body.innerText || '';
}
"""

session_stats = {
    "battles": 0, "wins": 0, "losses": 0, "other": 0,
    "rating": 0,
    "rewards": Counter(),      # название награды -> сумма за сессию
    "totals": {},              # название награды -> последнее значение «Всего»
    "buffs": Counter(),        # название бафа -> сколько раз выпал
    "rank": "", "rank_points": "",
}
panel_sample_saved = False
SIGNED = re.compile(r"^([+\-−–])\s*(\d[\d\s]*)$")


def clean(text):
    """Убирает эмодзи: IDLE не умеет их выводить."""
    return re.sub(r"[\U00010000-\U0010FFFF]", "", text or "").strip()


def parse_signed(value):
    m = SIGNED.match((value or "").strip())
    if not m:
        return None
    n = int(re.sub(r"\s", "", m.group(2)))
    return -n if m.group(1) in "-−–" else n


def parse_battle_panel(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    # берём только то, что после заголовка «Бой завершён», чтобы не цеплять фон
    for i, l in enumerate(lines):
        if re.fullmatch(r"бой завершен[ёе]н", l, re.I):
            lines = lines[i:]
            break

    result = {"outcome": "", "rewards": {}, "totals": {}, "buff": None,
              "rank": "", "rank_points": ""}
    for l in lines:
        if re.fullmatch(r"победа|поражение|ничья", l, re.I):
            result["outcome"] = l.upper()
            break

    for i, l in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        low = l.lower()
        if low == "ранг" and nxt:
            result["rank"] = nxt
        elif low == "очки ранга" and nxt:
            result["rank_points"] = nxt
        elif low == "новый баф" and nxt:
            desc = lines[i + 2] if i + 2 < len(lines) else ""
            result["buff"] = (nxt, desc)
        elif nxt and parse_signed(nxt) is not None and not SIGNED.match(l):
            label = l.upper()
            result["rewards"][label] = parse_signed(nxt)
            after = lines[i + 2] if i + 2 < len(lines) else ""
            m = re.search(r"всего:\s*([\d\s]+)", after, re.I)
            if m:
                result["totals"][label] = int(re.sub(r"\s", "", m.group(1)))
    return result


def record_battle_result(page):
    global panel_sample_saved
    text = ""
    for _ in range(10):
        try:
            text = page.evaluate(BATTLE_PANEL_JS)
        except Exception:
            text = ""
        if re.search(r"рейтинг", text, re.I):
            break
        time.sleep(0.5)

    if not panel_sample_saved and text:
        try:
            with open(str(PROJECT_DIR / "battle_panel_sample.txt"), "w", encoding="utf-8") as f:
                f.write(text)
            panel_sample_saved = True
        except Exception:
            pass

    res = parse_battle_panel(text)
    st = session_stats
    st["battles"] += 1
    outcome = res["outcome"]
    if outcome == "ПОБЕДА":
        st["wins"] += 1
    elif outcome == "ПОРАЖЕНИЕ":
        st["losses"] += 1
    else:
        st["other"] += 1

    rating = res["rewards"].pop("РЕЙТИНГ", None)
    if rating is not None:
        st["rating"] += rating
    for label, value in res["rewards"].items():
        st["rewards"][label] += value
    st["totals"].update(res["totals"])
    if res["rank"]:
        st["rank"] = clean(res["rank"])
        st["rank_points"] = clean(res["rank_points"])

    buff_text = ""
    if res["buff"]:
        name = clean(res["buff"][0])
        st["buffs"][name] += 1
        buff_text = f" | баф: {name} ({clean(res['buff'][1])})"

    rewards_text = "".join(f" | {clean(k).capitalize()} {v:+d}" for k, v in res["rewards"].items())
    rating_text = f"{rating:+d}" if rating is not None else "не найден"
    log(f"Бой: {outcome or 'результат не найден'} | рейтинг {rating_text}{rewards_text}{buff_text}")
    if not text or rating is None:
        log("Панель итогов разобрана не полностью, пример текста в battle_panel_sample.txt")

    battle_event({
        "event": "battle",
        "outcome": outcome or "?",
        "rating": rating,
        "rewards": {clean(k): v for k, v in res["rewards"].items()},
        "rank": clean(res["rank"]) if res["rank"] else "",
        "buff": clean(res["buff"][0]) if res["buff"] else "",
    })


def battle_event(event):
    record = dict(event)
    record.setdefault("time", datetime.now().isoformat(timespec="seconds"))
    try:
        with open(_journal(), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        log("Не удалось записать журнал боёв:", str(exc)[:120])


def read_battle_journal():
    journal = _journal()
    if not journal.exists():
        return []
    events = []
    try:
        for line in journal.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except Exception:
                continue
    except OSError:
        return []
    return events


def stats(days=None):
    """Статистика боёв из журнала (days=None — за всё время)."""
    events = read_battle_journal()
    if days:
        limit = time.time() - days * 86400
        filtered = []
        for event in events:
            try:
                ts = datetime.fromisoformat(event.get("time", "")).timestamp()
            except Exception:
                continue
            if ts >= limit:
                filtered.append(event)
        events = filtered

    wins = sum(1 for e in events if e.get("outcome") == "ПОБЕДА")
    losses = sum(1 for e in events if e.get("outcome") == "ПОРАЖЕНИЕ")
    other = len(events) - wins - losses
    rating = sum(e.get("rating") or 0 for e in events)
    total = wins + losses
    winrate = round(wins * 100 / total) if total else 0
    return {"battles": len(events), "wins": wins, "losses": losses, "other": other,
            "rating": rating, "winrate": winrate}



def print_battle_summary():
    st = session_stats
    if not st["battles"]:
        return
    print("\n========== СТАТИСТИКА КАРТ-БОЁВ ЗА СЕССИЮ ==========")
    print(f"Боёв: {st['battles']} | побед: {st['wins']} | поражений: {st['losses']} | прочее: {st['other']}")
    print(f"Рейтинг за сессию: {st['rating']:+d}")
    if st["rank"]:
        print(f"Текущий ранг: {st['rank']} ({st['rank_points']})")
    for label, value in st["rewards"].items():
        total = st["totals"].get(label)
        extra = f" (всего на аккаунте: {total})" if total is not None else ""
        print(f"{clean(label).capitalize()}: {value:+d}{extra}")
    if st["buffs"]:
        print(f"Баффов получено: {sum(st['buffs'].values())}")
        for name, count in st["buffs"].most_common():
            print(f"  {name}: {count}")
    else:
        print("Баффов получено: 0")
    print("====================================================")


def play_fight(page, wait_skip=300000):
    """Доигрывает уже открытый бой: пропуск -> итоги -> возврат."""
    skip_button = page.locator("button.battle-control__button--skip").first
    return_button = page.locator("a.battle-finish-panel__link").first

    try:
        skip_button.wait_for(state="visible", timeout=wait_skip)
    except PlaywrightTimeoutError:
        log("Бой не начался: кнопка «К итогам» не появилась.")
        return False

    if not click_and_verify(page, skip_button, "Пропуск боя", verify=return_button):
        return False

    try:
        record_battle_result(page)
    except Exception as exc:
        log("Не удалось прочитать итоги боя:", str(exc)[:120])

    time.sleep(random.uniform(0.8, 1.6))
    try:
        human_click(return_button)
    except Exception as exc:
        log("Не удалось вернуться со страницы боя:", str(exc)[:120])
        return False
    return True


def session_summary():
    st = session_stats
    total = st["wins"] + st["losses"]
    return {
        "battles": st["battles"],
        "wins": st["wins"],
        "losses": st["losses"],
        "rating": st["rating"],
        "winrate": round(st["wins"] * 100 / total) if total else 0,
        "rank": st["rank"],
        "points": st["rank_points"],
    }


def battle_round(page, need, should_stop=None):
    """Один круг: до `need` боёв. Возвращает число проведённых боёв."""
    if not goto(page, BATTLE_URL):
        log("Не удалось открыть страницу карт-боёв.")
        return 0

    find_battle = page.locator("button.battle-home__play[data-battle-start]")
    skip_button = page.locator("button.battle-control__button--skip")
    return_button = page.locator("a.battle-finish-panel__link[href='/battle']")

    completed = 0

    while completed < need:
        if should_stop and should_stop():
            print("Бои остановлены.")
            break
        print(f"\n--- Бой {completed + 1} из {need} ---")

        if not click_and_verify(page, find_battle, "Поиск боя", verify=skip_button):
            print("Начало боя не подтверждено. Прерываю круг.")
            break

        print("Экран боя открыт. Ожидаем кнопку «К итогам»...")

        try:
            skip_button.wait_for(state="visible", timeout=300000)
        except PlaywrightTimeoutError:
            print("Кнопка «К итогам» не появилась за 5 минут.")
            break

        if not click_and_verify(page, skip_button, "Переход к итогам", verify=return_button):
            print("Переход к итогам не подтверждён.")
            break

        try:
            record_battle_result(page)
        except Exception as e:
            print(f"Не удалось прочитать итоги боя: {e}")

        if not click_and_verify(page, return_button, "Возврат в штаб", verify=find_battle):
            print("Возвращение в штаб не подтверждено.")
            break

        wait = random.uniform(*RETURN_WAIT)
        print(f"Ожидаем {wait:.1f} секунды...")
        time.sleep(wait)

        try:
            find_battle.wait_for(state="visible", timeout=15000)
            if not find_battle.is_enabled():
                print("Кнопка «Найти бой» недоступна.")
                break
        except PlaywrightTimeoutError:
            print("Штаб не готов к следующему бою.")
            break

        completed += 1
        print(f"Завершено боёв: {completed}/{need}")

    return completed


def run_battles(page, battles_count, should_stop=None):
    """Проводит не меньше заданного числа боёв (None = без лимита)."""
    unlimited = battles_count is None
    goal = "без лимита" if unlimited else f"нужно {battles_count}"
    print(f"\n=== КАРТ-БОИ: {goal} ===")
    print("Остановить бои и вернуться в меню: Ctrl+C")

    total = 0
    attempt = 0
    stalled = 0

    try:
        while unlimited or total < battles_count:
            if should_stop and should_stop():
                log("Бои остановлены пользователем.")
                break
            attempt += 1
            need = 10 ** 6 if unlimited else battles_count - total
            got = battle_round(page, need, should_stop=should_stop)
            total += got

            if not unlimited and total >= battles_count:
                break
            if should_stop and should_stop():
                log("Бои остановлены пользователем.")
                break

            stalled = 0 if got > 0 else stalled + 1
            if unlimited and got == 0:
                log(f"Бои закончились (энергия/лимит): всего {total}.")
                break
            if stalled >= RETRY_ROUNDS:
                log(f"{stalled} кругов без результата: {total}. Останавливаюсь.")
                break
            if attempt >= MAX_ROUNDS:
                log(f"Лимит {MAX_ROUNDS} кругов: {total}. Останавливаюсь.")
                break

            pause = random.uniform(*ROUND_PAUSE)
            log(f"Круг дал {got} боёв, всего {total}. "
                f"Возвращаюсь на главную, следующий круг через {pause:.0f} сек.")
            open_page(page, HOME_URL)
            time.sleep(pause)
    except KeyboardInterrupt:
        print("\nБои остановлены вручную.")
    finally:
        print_battle_summary()

    print(f"\nИтог: {total} боёв." + ("" if unlimited else f" (цель {battles_count})"))
    return total
