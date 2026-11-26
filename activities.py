"""Ежедневные задания, бафы и вечерний кубок."""

import random
import time
from datetime import datetime

import battles
from common import BASE, human_click, log, open_page
from config import CFG as cfg

BATTLE_HOME_URL = BASE + "/battle"
TOURNAMENT_URL = BASE + "/battle/tournament"

BUFF_LIST_JS = r"""
() => Array.from(document.querySelectorAll('[data-battle-buff-item]')).map(item => {
    const input = item.querySelector('input[name="battle_buff_id"]');
    const txt = e => e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '';
    return {
        id: input ? input.value : null,
        name: txt(item.querySelector('.battle-home__buff-info strong')),
        short: txt(item.querySelector('.battle-home__buff-info small')),
        desc: txt(item.querySelector('.battle-home__buff-info em')),
        count: txt(item.querySelector('.battle-home__buff-count')),
        active: item.classList.contains('battle-home__buff--active'),
        disabled: input ? input.disabled : true
    };
})
"""

DAILY_JS = r"""
() => Array.from(document.querySelectorAll('[data-daily-quest]')).map(q => {
    const txt = e => e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '';
    return {
        id: q.getAttribute('data-daily-quest-id'),
        title: txt(q.querySelector('.battle-home__quest-info b')),
        reward: txt(q.querySelector('.battle-home__quest-info small')),
        progress: txt(q.querySelector('.battle-home__quest-progress span')),
        claimable: !!q.querySelector('[data-daily-claim]'),
        button: txt(q.querySelector('button'))
    };
})
"""

ACTIVE_BUFF_JS = r"""
() => {
    const e = document.querySelector('[data-battle-active-buff-name]');
    return e ? e.textContent.trim() : null;
}
"""

CUP_JS = r"""
() => {
    const root = document.querySelector('.battle-tournament');
    if (!root) return null;
    const stateEl = root.querySelector('[data-cup-state]');
    let cup = null;
    try { cup = stateEl ? JSON.parse(stateEl.textContent) : null; } catch (e) { return {error: String(e)}; }
    if (!cup) return null;
    const action = root.querySelector('[data-cup-action]');
    const txt = e => e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '';
    return {
        cup: cup,
        is_open: !!cup.is_open,
        status: txt(root.querySelector('[data-cup-status]')),
        action_text: txt(action),
        action_disabled: action ? action.disabled : true,
        urls: {
            start: root.dataset.cupStartUrl,
            cancel: root.dataset.cupCancelUrl,
            queue: root.dataset.cupQueueUrl
        }
    };
}
"""


# =====================================================================
#                              БАФЫ
# =====================================================================
def open_battle_home(page):
    if open_page(page, BATTLE_HOME_URL) == 0:
        return False
    try:
        page.wait_for_selector(".battle-home", timeout=20000)
    except Exception:
        log("Боевой штаб не загрузился.")
        return False
    return True


def read_buffs(page):
    try:
        return page.evaluate(BUFF_LIST_JS)
    except Exception as exc:
        log("Не удалось прочитать бафы:", str(exc)[:120])
        return []


def active_buff(page):
    try:
        return page.evaluate(ACTIVE_BUFF_JS)
    except Exception:
        return None


def find_buff(buffs, wanted):
    """Ищет баф по id или по части названия."""
    wanted = str(wanted).strip().lower()
    if not wanted:
        return None
    for buff in buffs:
        if str(buff.get("id")) == wanted:
            return buff
    for buff in buffs:
        if wanted in (buff.get("name") or "").lower():
            return buff
    return None


def buffs_text(page):
    buffs = read_buffs(page)
    if not buffs:
        return "Бафы не нашлись на странице."
    current = next((b for b in buffs if b["active"]), None)
    lines = [f"Активный баф: {current['name'] if current else 'не выбран'}", ""]
    for buff in buffs:
        mark = "*" if buff["active"] else " "
        lines.append(f"{mark}{buff['id']:>2}. {buff['name']} ({buff['short']}) — {buff['count']}")
    return "\n".join(lines)


def _open_buff_modal(page):
    human_click(page.locator("[data-battle-buff-open]").first)
    page.wait_for_function(
        "() => !!document.querySelector('[data-battle-buff-modal].battle-home__modal--active')",
        timeout=10000)


def select_buff(page, wanted):
    """Выбирает баф по id или названию. Возвращает (ok, сообщение)."""
    if not open_battle_home(page):
        return False, "боевой штаб не открылся"

    buffs = read_buffs(page)
    if not buffs:
        return False, "не нашёл список бафов на странице"

    match = find_buff(buffs, wanted)
    if not match:
        names = ", ".join(f"{b['id']} — {b['name']}" for b in buffs)
        return False, f"баф {wanted!r} не найден. Есть: {names}"
    if match["disabled"]:
        return False, f"баф «{match['name']}» недоступен"
    if match["active"]:
        return True, f"уже выбран: {match['name']}"

    try:
        _open_buff_modal(page)
    except Exception as exc:
        return False, f"модалка бафов не открылась: {str(exc)[:80]}"

    item = page.locator(f'[data-battle-buff-item]:has(input[value="{match["id"]}"])').first
    try:
        with page.expect_response(
            lambda r: "/battle/buff/select" in r.url and r.request.method == "POST",
            timeout=15000,
        ) as info:
            human_click(item)
        response = info.value
        data = {}
        if response.status == 200:
            try:
                data = response.json()
            except Exception:
                data = {}
    except Exception as exc:
        return False, f"выбор бафа не прошёл: {str(exc)[:100]}"

    page.wait_for_timeout(700)
    now = active_buff(page)
    expected = (data.get("buff") or {}).get("name") if isinstance(data, dict) else None
    if now and (not expected or now == expected):
        return True, f"выбран баф: {now}"
    return False, f"после нажатия активным остался {now!r}"


def clear_buff(page):
    """Снимает активный баф."""
    if not open_battle_home(page):
        return False, "боевой штаб не открылся"
    buffs = read_buffs(page)
    current = next((b for b in buffs if b["active"]), None)
    if not current:
        return True, "баф и так не выбран"

    try:
        _open_buff_modal(page)
        item = page.locator(f'[data-battle-buff-item]:has(input[value="{current["id"]}"])').first
        with page.expect_response(
            lambda r: "/battle/buff/select" in r.url and r.request.method == "POST",
            timeout=15000,
        ) as info:
            human_click(item)
        response = info.value
    except Exception as exc:
        return False, f"не удалось снять баф: {str(exc)[:100]}"

    page.wait_for_timeout(700)
    now = active_buff(page)
    if not now or now == "Не выбран":
        return True, "баф снят"
    return False, f"баф остался: {now}"


def auto_buff(page, wanted=None):
    """Выбор бафа из конфига. Возвращает (ok, сообщение) или None, если не настроено."""
    wanted = wanted if wanted is not None else cfg.battles.auto_buff
    if not wanted:
        return None
    return select_buff(page, wanted)


# =====================================================================
#                             ДЕЙЛИКИ
# =====================================================================
def read_daily(page):
    try:
        return page.evaluate(DAILY_JS)
    except Exception as exc:
        log("Не удалось прочитать дейлики:", str(exc)[:120])
        return []


def daily_text(page):
    quests = read_daily(page)
    if not quests:
        return "Дейлики не нашлись на странице."
    ready = [q for q in quests if q["claimable"]]
    lines = [f"Дейлики: {len(ready)} готово к сбору из {len(quests)}"]
    for quest in quests:
        mark = "+" if quest["claimable"] else " "
        lines.append(f"{mark} {quest['title']}: {quest['progress']} — {quest['reward']}")
    return "\n".join(lines)


def claim_daily(page, say=None):
    """Забирает все готовые дейлики. Возвращает список забранных."""
    claimed = []
    if not open_battle_home(page):
        return claimed

    for _ in range(15):
        quests = read_daily(page)
        ready = [q for q in quests if q["claimable"]]
        if not ready:
            break
        quest = ready[0]
        button = page.locator(
            f'[data-daily-quest][data-daily-quest-id="{quest["id"]}"] [data-daily-claim]').first
        try:
            with page.expect_response(
                lambda r: "daily-quests/claim" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as info:
                human_click(button)
            response = info.value
            data = {}
            if response.status == 200:
                try:
                    data = response.json()
                except Exception:
                    data = {}
            claimed.append({"title": quest["title"], "reward": quest["reward"], "data": data})
            log(f"Забран дейлик: {quest['title']} — {quest['reward']}")
            if say:
                say(f"Забрал: {quest['title']} — {quest['reward']}")
            page.wait_for_timeout(800)
        except Exception as exc:
            log("Не удалось забрать дейлик:", str(exc)[:120])
            break
    return claimed


def run_daily(page, say=None):
    """Собирает дейлики и возвращает сводку."""
    claimed = claim_daily(page, say=say)
    quests = read_daily(page)
    return {
        "claimed": claimed,
        "left": sum(1 for q in quests if q["claimable"]),
        "total": len(quests),
        "quests": quests,
    }


def daily_summary_text(result):
    claimed = result.get("claimed") or []
    if claimed:
        lines = [f"🎁 Забрано дейликов: {len(claimed)}"]
        for item in claimed:
            lines.append(f"  {item['title']} — {item['reward']}")
    else:
        lines = ["Готовых дейликов нет."]
    total = result.get("total") or 0
    if total:
        lines.append(f"Всего заданий: {total}, в процессе: {max(0, total - len(claimed))}")
    return "\n".join(lines)


# =====================================================================
#                           ВЕЧЕРНИЙ КУБОК
# =====================================================================
def fmt_ts(value):
    try:
        return datetime.fromtimestamp(int(value)).strftime("%d.%m %H:%M")
    except Exception:
        return "?"


def cup_state(page):
    if open_page(page, TOURNAMENT_URL) == 0:
        return None
    try:
        page.wait_for_selector(".battle-tournament", timeout=20000)
    except Exception:
        return None
    return page.evaluate(CUP_JS)


def cup_text(state):
    if not state:
        return "Страница кубка не открылась."
    cup = state.get("cup") or {}
    if not state.get("is_open"):
        status = state.get("status") or ""
        head = "" if status.lower().startswith("кубок закрыт") else "Кубок закрыт. "
        return (f"{head}{status}\n"
                f"Следующее открытие: {fmt_ts(cup.get('next_opens_at'))}\n"
                "Каждый день 19:00–22:00 МСК.")
    rounds = cup.get("rounds") or []
    won = sum(1 for r in rounds if r.get("status") == "won")
    lines = [
        f"Кубок открыт до {fmt_ts(cup.get('closes_at'))}",
        f"Стадия: {cup.get('stage', 0) + 1}/4, побед: {won}",
        f"Статус: {cup.get('attempt_status')}",
    ]
    for rnd in rounds:
        lines.append(f"  {rnd.get('label')}: {rnd.get('status')}")
    return "\n".join(lines)


def run_cup(page, max_fights=None, should_stop=None, say=None):
    """Пробует пройти вечерний кубок. Возвращает сводку."""
    max_fights = int(max_fights or cfg.cup.max_fights)
    summary = {"fights": 0, "won": 0, "lost": 0, "error": None, "status": ""}

    state = cup_state(page)
    if not state:
        summary["error"] = "страница кубка не открылась"
        return summary
    if not state.get("is_open"):
        summary["error"] = cup_text(state)
        return summary

    for fight_no in range(1, max_fights + 1):
        if should_stop and should_stop():
            summary["status"] = "остановлено пользователем"
            break

        state = cup_state(page)
        if not state:
            summary["error"] = "страница кубка пропала"
            break
        cup = state.get("cup") or {}
        if cup.get("attempt_status") in ("champion", "eliminated"):
            summary["status"] = "кубок завершён: " + str(cup.get("attempt_status"))
            break
        if state.get("action_disabled"):
            summary["status"] = "кнопка поиска недоступна: " + (state.get("status") or "")
            break

        log(f"Кубок: ищу соперника (бой {fight_no}/{max_fights})")
        start_url = page.url
        try:
            human_click(page.locator("[data-cup-action]").first)
        except Exception as exc:
            summary["error"] = f"не нажалась кнопка поиска: {str(exc)[:80]}"
            break

        matched = False
        deadline = time.time() + int(cfg.cup.search_timeout)
        while time.time() < deadline:
            time.sleep(1)
            if should_stop and should_stop():
                break
            if page.url.split("?")[0] != start_url.split("?")[0]:
                matched = True
                break
        if not matched:
            summary["status"] = "соперник не нашёлся за отведённое время"
            try:
                human_click(page.locator("[data-cup-action]").first)
            except Exception:
                pass
            break

        log("Кубок: бой найден, играю")
        ok = battles.play_fight(page)
        summary["fights"] += 1
        if ok:
            summary["won"] += 1
        else:
            summary["lost"] += 1
        if say:
            say(f"Кубок, бой {fight_no}: {'победа' if ok else 'не получилось'}")
        time.sleep(random.uniform(cfg.cup.pause_min, cfg.cup.pause_max))

    state = cup_state(page)
    if state:
        summary["status"] = (state.get("cup") or {}).get("attempt_status", summary["status"])
    return summary


def cup_summary_text(summary):
    lines = [f"Кубок: боёв {summary.get('fights', 0)}, "
             f"побед {summary.get('won', 0)}, осечек {summary.get('lost', 0)}"]
    if summary.get("error"):
        lines.append(str(summary["error"]))
    if summary.get("status"):
        lines.append(f"Статус: {summary['status']}")
    return "\n".join(lines)
