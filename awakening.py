"""Пробуждение карт и снятие пробуждения.

Правило годности: ATK >= min_atk ИЛИ HP >= min_hp (значения в конфиге).
Снимаем только те карты, которые пробудились в этом запуске и не прошли порог.
"""

import json
import random
import re
import threading
import time
from datetime import datetime

import common
from common import (
    BASE,
    PROJECT_DIR,
    atomic_write_json,
    human_click,
    is_logged_in,
    log,
    open_page,
    pagination,
    read_json,
    turn_next_page,
)
from config import CFG as cfg

AWAKENING_URL = BASE + "/battle/awakening"
UNAWAKEN_URL = BASE + "/battle/unawaken"

MIN_ATK = cfg.awakening.min_atk
MIN_HP = cfg.awakening.min_hp

# пороги на конкретный запуск (у каждого пользователя свои, поэтому в потоке)
_local = threading.local()


def set_thresholds(min_atk=None, min_hp=None):
    _local.min_atk = int(min_atk) if min_atk else None
    _local.min_hp = int(min_hp) if min_hp else None


def reset_thresholds():
    _local.min_atk = None
    _local.min_hp = None


def current_thresholds():
    return (getattr(_local, "min_atk", None) or MIN_ATK,
            getattr(_local, "min_hp", None) or MIN_HP)
MAX_CARDS = cfg.awakening.max_cards
REPEAT = bool(cfg.awakening.repeat)
MAX_ROUNDS = cfg.awakening.max_rounds
PAUSE = (cfg.awakening.pause_min, cfg.awakening.pause_max)
RELOAD_EVERY = cfg.awakening.reload_every
SKIP_IN_TRADE = cfg.awakening.skip_in_trade
MAX_PAGES = cfg.awakening.max_pages

UNAWAKEN_ENABLED = cfg.awakening.unawaken.enabled
UNAWAKEN_MODE = str(cfg.awakening.unawaken.mode)
UNAWAKEN_MAX_PER_RUN = cfg.awakening.unawaken.max_per_run
UNAWAKEN_BATCH = max(1, int(cfg.awakening.unawaken.batch_size))
UNAWAKEN_PAUSE = (cfg.awakening.unawaken.pause_min, cfg.awakening.unawaken.pause_max)
UNAWAKEN_REQUIRE_MATCH = cfg.awakening.unawaken.require_match

AWAKEN_CONTAINER = ".card-inventory-container--battle-awakening"
AWAKEN_CARDS = AWAKEN_CONTAINER + " .card-filter-list__card[data-id]"
UNAWAKEN_CONTAINER = ".card-inventory-container--battle-unawaken"
UNAWAKEN_CARDS = UNAWAKEN_CONTAINER + " .card-filter-list__card[data-id]"

JOURNAL = PROJECT_DIR / "awakening_results.jsonl"
QUEUE_FILE = PROJECT_DIR / "awakening_failed_cards.json"
SUMMARY_FILE = PROJECT_DIR / "awakening_summary.json"
DIAG_FILE = PROJECT_DIR / "awakening_diagnostics.txt"


def _journal():
    return common.user_path("awakening_results.jsonl")


def _queue_file():
    return common.user_path("awakening_failed_cards.json")


def _summary_file():
    return common.user_path("awakening_summary.json")


def _diag_file():
    return common.user_path("awakening_diagnostics.txt")

AWAKEN_STATE_JS = r"""
() => {
    const txt = s => { const e = document.querySelector(s); return e ? e.textContent.replace(/\s+/g, ' ').trim() : null; };
    const num = s => { const v = txt(s); if (v === null) return null; const m = v.match(/-?\d+/); return m ? parseInt(m[0], 10) : null; };
    const root = document.querySelector('.card-inventory-container--battle-awakening');
    const cards = root ? Array.from(root.querySelectorAll('.card-filter-list__card[data-id]')).map(c => ({
        id: c.getAttribute('data-id'),
        rank: c.getAttribute('data-rank'),
        trade: c.getAttribute('data-in-trade') === '1',
        awakened: c.classList.contains('battle-awakening-card--awakened')
                  || c.getAttribute('data-awakened') === '1',
        selected: c.classList.contains('battle-awakening-card--selected')
    })) : null;
    return {
        free: num('[data-awakening-free-left]'),
        energy: num('[data-awakening-energy]'),
        cost: txt('[data-awakening-cost]'),
        cards: cards
    };
}
"""

UNAWAKEN_STATE_JS = r"""
() => {
    const root = document.querySelector('.battle-unawaken');
    if (!root) return {loaded: null, countText: null, selectedCount: 0, cards: null};
    const grid = root.querySelector('.card-filter-list__items');
    const form = root.querySelector('.card-filter-form');
    const countEl = root.querySelector('[data-unawaken-count]');
    const cards = grid ? Array.from(grid.querySelectorAll('.card-filter-list__card[data-id]')).map(c => ({
        id: c.getAttribute('data-id'),
        rank: c.getAttribute('data-rank'),
        atk: parseInt(c.getAttribute('data-battle-attack') || '0', 10),
        hp: parseInt(c.getAttribute('data-battle-health') || '0', 10),
        crit: parseInt(c.getAttribute('data-battle-crit') || '0', 10),
        lock: c.getAttribute('data-is-lock') === '1',
        trade: c.getAttribute('data-in-trade') === '1',
        checked: c.getAttribute('aria-checked') === 'true'
    })) : null;
    return {
        loaded: form ? form.getAttribute('data-card-filter-loaded') : null,
        countText: countEl ? countEl.textContent.trim() : null,
        selectedCount: grid ? grid.querySelectorAll('.battle-unawaken__card--selected').length : 0,
        cards: cards
    };
}
"""

AWAKEN_DIAG_JS = r"""
() => {
    const cls = e => (e ? e.className : null);
    const attrs = e => e ? Object.fromEntries(Array.from(e.attributes)
        .filter(a => a.name.startsWith('data-'))
        .map(a => [a.name, a.value])) : {};
    const root = document.querySelector('.battle-awakening, .battle-unawaken');
    const cards = Array.from(document.querySelectorAll('.card-filter-list__card[data-id]'));
    return {
        rootClass: cls(root),
        rootData: attrs(root),
        cardsCount: cards.length,
        sample: cards.slice(0, 4).map(c => Object.assign({}, attrs(c), {class: cls(c)})),
        controls: Array.from(document.querySelectorAll(
            '[data-awakening-submit], [data-awakening-free-left], [data-awakening-energy], ' +
            '[data-unawaken-submit], [data-unawaken-accept], [data-unawaken-understand], ' +
            '[data-unawaken-count], [data-unawaken-clear], [data-unawaken-select-page]'
        )).map(b => ({
            tag: b.tagName, class: cls(b), disabled: !!b.disabled,
            text: (b.innerText || '').trim().slice(0, 40)
        })),
        text: (document.body.innerText || '').replace(/\n{2,}/g, '\n').slice(0, 1200)
    };
}
"""


# =====================================================================
#                            ЖУРНАЛ И ОЧЕРЕДЬ
# =====================================================================
def awaken_number(value):
    """Аккуратно приводит число из JSON/атрибута к int (или None)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    match = re.search(r"-?\d+", str(value or ""))
    return int(match.group(0)) if match else None


def awaken_event(event):
    record = dict(event)
    record.setdefault("time", datetime.now().isoformat(timespec="seconds"))
    try:
        with open(_journal(), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        log("Не удалось записать журнал пробуждения:", str(exc)[:120])


def load_awaken_queue():
    data = read_json(_queue_file(), [])
    return data if isinstance(data, list) else []


def save_awaken_queue(items):
    atomic_write_json(_queue_file(), items)


def queue_awaken_failed(candidate, reason):
    card_id = str(candidate.get("id") or "")
    if not card_id:
        return
    items = [c for c in load_awaken_queue() if str(c.get("id")) != card_id]
    items.append({
        "id": card_id,
        "rank": candidate.get("rank", ""),
        "atk": candidate.get("atk"),
        "hp": candidate.get("hp"),
        "crit": candidate.get("crit"),
        "seal": candidate.get("seal", ""),
        "reason": reason,
        "queued": datetime.now().isoformat(timespec="seconds"),
    })
    save_awaken_queue(items)


def drop_from_awaken_queue(card_id):
    items = [c for c in load_awaken_queue() if str(c.get("id")) != str(card_id)]
    save_awaken_queue(items)


# =====================================================================
#                            ОТКРЫТИЕ СТРАНИЦ
# =====================================================================
def open_awakening_page(page):
    if open_page(page, AWAKENING_URL) == 0:
        return False
    if not is_logged_in(page):
        log("Нет авторизации на странице пробуждения. Войди в аккаунт и повтори.")
        return False
    try:
        page.wait_for_selector(".battle-awakening", timeout=20000)
    except Exception:
        log("Страница пробуждения не загрузилась.")
        return False
    return True


def open_unawaken_page(page):
    if open_page(page, UNAWAKEN_URL) == 0:
        return False
    if not is_logged_in(page):
        log("Нет авторизации на странице снятия. Войди в аккаунт и повтори.")
        return False
    try:
        page.wait_for_selector(".battle-unawaken", timeout=20000)
    except Exception:
        log("Страница снятия пробуждения не загрузилась.")
        return False
    wait_unawaken_loaded(page)
    return True


def wait_unawaken_loaded(page):
    try:
        page.wait_for_function(
            "() => { const f = document.querySelector('.card-filter-form');"
            " return !f || f.getAttribute('data-card-filter-loaded') === '1'; }",
            timeout=20000,
        )
    except Exception:
        pass


def read_awaken_state(page):
    try:
        return page.evaluate(AWAKEN_STATE_JS)
    except Exception as exc:
        log("Не удалось прочитать состояние пробуждения:", str(exc)[:120])
        return {"free": None, "energy": None, "cost": None, "cards": None}


def read_unawaken_state(page):
    try:
        return page.evaluate(UNAWAKEN_STATE_JS)
    except Exception as exc:
        log("Не удалось прочитать состояние снятия:", str(exc)[:120])
        return {"loaded": None, "countText": None, "selectedCount": 0, "cards": None}


# =====================================================================
#                              ПРОБУЖДЕНИЕ
# =====================================================================
def select_awaken_card(page, card_id):
    """Выбирает карту на странице пробуждения и проверяет, что кнопка активна."""
    selector = f'{AWAKEN_CONTAINER} .card-filter-list__card[data-id="{card_id}"]'
    try:
        human_click(page.locator(selector).first)
    except Exception as exc:
        log("Не удалось нажать карту", card_id, "-", str(exc)[:120])
        return False

    try:
        page.wait_for_function(
            "id => {"
            f" const c = document.querySelector('{AWAKEN_CONTAINER} "
            ".card-filter-list__card[data-id=\"' + id + '\"]');"
            " return c && c.classList.contains('battle-awakening-card--selected');"
            "}",
            arg=card_id,
            timeout=10000,
        )
    except Exception:
        log("Карта", card_id, "не выделилась (возможно, уже пробуждена).")
        return False

    try:
        if not page.locator("[data-awakening-submit]").first.is_enabled():
            log("Кнопка «Пробудить карту» недоступна.")
            return False
    except Exception:
        return False
    return True


def do_awaken(page, card_id):
    """Нажимает «Пробудить карту» и разбирает ответ сервера."""
    button = page.locator("[data-awakening-submit]").first
    try:
        if not button.is_enabled():
            return {"ok": False, "status": 0, "reason": "кнопка недоступна"}
        with page.expect_response(
            lambda r: "/battle/card/awaken" in r.url and r.request.method == "POST",
            timeout=30000,
        ) as response_info:
            human_click(button)
        response = response_info.value
    except Exception as exc:
        return {"ok": False, "status": 0, "reason": "нет ответа сервера: " + str(exc)[:120]}

    status = response.status
    data = None
    text = ""
    try:
        data = response.json()
    except Exception:
        try:
            text = response.text()[:300]
        except Exception:
            pass

    if status != 200:
        message = ""
        if isinstance(data, dict):
            message = data.get("message") or ""
            errors = data.get("errors")
            if not message and isinstance(errors, dict):
                message = " ".join(str(v) for v in errors.values())
        log(f"Сервер вернул {status}:", (message or text or "без текста")[:200])
        return {"ok": False, "status": status, "reason": message or text or f"HTTP {status}"}

    if not isinstance(data, dict) or not isinstance(data.get("card"), dict):
        log("В ответе нет данных карты:", str(data)[:200])
        return {"ok": False, "status": status, "reason": "нет данных карты"}

    if data.get("success") is False:
        log("Сервер не подтвердил пробуждение:", str(data.get("message") or "")[:150])
        return {"ok": False, "status": status, "reason": "success=false"}

    return {"ok": True, "status": status, "data": data}


def evaluate_awakened_card(card):
    """Применяет правило ATK >= min_atk ИЛИ HP >= min_hp."""
    min_atk, min_hp = current_thresholds()
    atk = awaken_number(card.get("attack"))
    hp = awaken_number(card.get("health"))
    crit = awaken_number(card.get("crit_chance"))
    seal = card.get("seal") if isinstance(card.get("seal"), dict) else {}
    if atk is None or hp is None:
        verdict = "unknown"
    elif atk >= min_atk or hp >= min_hp:
        verdict = "keep"
    else:
        verdict = "needs_removal"
    return {
        "id": str(card.get("card_user_id") or ""),
        "name": card.get("name") or "",
        "rank": card.get("rank") or "",
        "atk": atk,
        "hp": hp,
        "crit": crit,
        "seal": (seal.get("name") or "") if seal else "",
        "verdict": verdict,
    }


def _first_available(cards):
    return next(
        (c for c in cards
         if not c["awakened"] and not c["selected"]
         and not (SKIP_IN_TRADE and c["trade"])),
        None,
    )


def _awakening_pass(page, do_removal=True, interactive=True, should_stop=None):
    """Один круг: пробудить всё доступное и снять неудачное. Возвращает session."""
    log("Открываю страницу пробуждения...")
    if not open_awakening_page(page):
        return None

    state = read_awaken_state(page)
    if state.get("cards") is None:
        log("Не нашёл список карт на странице пробуждения.")
        return None
    log(f"Бесплатных пробуждений: {state.get('free')} | "
        f"энергия пробуждения: {state.get('energy')} | "
        f"карт в списке: {len(state['cards'])}")

    session = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "awakened": 0, "kept": 0, "needs_removal": 0, "unknown": 0,
        "errors": 0, "skipped": 0, "candidates": [],
    }

    processed = 0
    error_streak = 0
    empty_passes = 0
    turns = 0
    interrupted = False

    try:
        while True:
            if should_stop and should_stop():
                interrupted = True
                log("Пробуждение остановлено пользователем.")
                break
            if MAX_CARDS and processed >= MAX_CARDS:
                log(f"Достигнут лимит {MAX_CARDS} карт за запуск.")
                break

            state = read_awaken_state(page)
            cards = state.get("cards")
            if cards is None:
                log("Список карт не читается, обновляю страницу.")
                page.reload(wait_until="domcontentloaded")
                time.sleep(random.uniform(2, 4))
                continue

            free = state.get("free") or 0
            energy = state.get("energy") or 0
            if free <= 0 and energy <= 0:
                log("Энергия пробуждения закончилась (0 бесплатных, 0 энергии).")
                break

            card = _first_available(cards)
            if card is None:
                info = pagination(page, AWAKEN_CONTAINER, AWAKEN_CARDS)
                if (info.get("hasNext") and turns < MAX_PAGES
                        and turn_next_page(page, AWAKEN_CONTAINER, AWAKEN_CARDS)):
                    turns += 1
                    log(f"На странице пусто, перехожу на {info.get('current', 1) + 1}-ю.")
                    continue

                empty_passes += 1
                if empty_passes > 1:
                    log("Непробуждённых карт больше нет.")
                    break
                log("Обхожу список заново, обновляю страницу...")
                turns = 0
                page.reload(wait_until="domcontentloaded")
                time.sleep(random.uniform(2, 4))
                continue

            empty_passes = 0
            card_id = str(card["id"])
            log(f"Пробуждаю {card_id} (ранг {card['rank']}, "
                f"бесплатных {free}, энергии {energy})...")

            if not select_awaken_card(page, card_id):
                session["skipped"] += 1
                error_streak += 1
                if error_streak >= 3:
                    log("Три карты подряд не выделяются — останавливаюсь.")
                    break
                time.sleep(random.uniform(2, 4))
                continue

            result = do_awaken(page, card_id)
            if not result["ok"]:
                session["errors"] += 1
                error_streak += 1
                log("Пробуждение не удалось:", result.get("reason"))
                if result.get("status") in (0, 419, 429):
                    wait = random.uniform(20, 45)
                    log(f"Пауза {wait:.0f} сек перед следующей попыткой...")
                    time.sleep(wait)
                if error_streak >= 3:
                    log("Три ошибки подряд — останавливаюсь.")
                    break
                page.reload(wait_until="domcontentloaded")
                time.sleep(random.uniform(2, 4))
                continue

            error_streak = 0
            data = result["data"]
            card_data = data.get("card") or {}
            info = evaluate_awakened_card(card_data)
            info["id"] = info["id"] or card_id
            info["rank"] = info["rank"] or card["rank"]
            processed += 1
            session["awakened"] += 1

            if info["verdict"] == "keep":
                session["kept"] += 1
                log(f"  ATK {info['atk']} | HP {info['hp']} | CRIT {info['crit']}% | "
                    f"печать: {info['seal'] or 'нет'} -> оставляю")
            elif info["verdict"] == "needs_removal":
                session["needs_removal"] += 1
                session["candidates"].append(info)
                log(f"  ATK {info['atk']} | HP {info['hp']} | CRIT {info['crit']}% | "
                    f"печать: {info['seal'] or 'нет'} -> в список на снятие")
            else:
                session["unknown"] += 1
                log("  ATK/HP не прочитались из ответа — карту не трогаю:",
                    str(card_data)[:200])

            event = {
                "event": "awaken",
                "card_user_id": info["id"],
                "rank": info["rank"],
                "name": info["name"],
                "atk": info["atk"],
                "hp": info["hp"],
                "crit": info["crit"],
                "seal": info["seal"],
                "verdict": info["verdict"],
                "free_left": data.get("free_left"),
                "energy": data.get("awakening_energy"),
            }
            if info["verdict"] == "unknown":
                event["raw"] = card_data
            awaken_event(event)

            if RELOAD_EVERY and processed % RELOAD_EVERY == 0:
                log("Обновляю страницу для синхронизации списка...")
                turns = 0
                page.reload(wait_until="domcontentloaded")
                time.sleep(random.uniform(2, 4))

            time.sleep(random.uniform(*PAUSE))
    except KeyboardInterrupt:
        interrupted = True
        log("Пробуждение остановлено вручную.")

    if session["candidates"]:
        if interrupted:
            log("Запуск прерван вручную: снятие сразу не выполняю, карты добавлены в очередь "
                f"{_queue_file().name}. Снять их можно пунктом 3 меню пробуждения.")
            for card in session["candidates"]:
                queue_awaken_failed(card, "снятие отложено: запуск прерван вручную")
        elif do_removal:
            remove_awakenings(page, session["candidates"], session, interactive=interactive)
        else:
            log("Снятие отключено для этого запуска — карты остаются пробуждёнными.")
    else:
        log("Неудачных пробуждений нет — снимать нечего.")

    return session


def _merge_sessions(total, part):
    for key in ("awakened", "kept", "needs_removal", "unknown", "errors", "skipped"):
        total[key] += part.get(key, 0)
    total["removed"] += part.get("removed") or []
    total["remove_failed"] += part.get("remove_failed") or []
    if part.get("candidates"):
        total["candidates"] = part["candidates"]
    return total


def current_energy(page):
    """(бесплатные, энергия) или (None, None), если страница не читается."""
    state = read_awaken_state(page)
    if state.get("cards") is None and state.get("energy") is None:
        return None, None
    return state.get("free") or 0, state.get("energy") or 0


def run_awakening(page, do_removal=True, interactive=True, should_stop=None,
                  repeat=None, max_rounds=None):
    """Крутит круги «пробуждение -> снятие», пока есть энергия и карты."""
    if repeat is None:
        repeat = REPEAT
    if max_rounds is None:
        max_rounds = MAX_ROUNDS

    print("\n=== ПРОБУЖДЕНИЕ КАРТ ===")
    if repeat:
        print("Режим: цикл до пустой энергии (Ctrl+C или /stop — остановить)")
    if interactive:
        print("Остановить пробуждение и вернуться в меню: Ctrl+C")

    total = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "awakened": 0, "kept": 0, "needs_removal": 0, "unknown": 0,
        "errors": 0, "skipped": 0, "candidates": [],
        "removed": [], "remove_failed": [], "rounds": 0,
    }

    round_no = 0
    while True:
        round_no += 1
        session = _awakening_pass(page, do_removal=do_removal,
                                  interactive=interactive, should_stop=should_stop)
        if session is None:
            round_no -= 1
            break

        total = _merge_sessions(total, session)
        log(f"Круг {round_no}: пробуждено {session['awakened']}, "
            f"оставлено {session['kept']}, на снятие {session['needs_removal']}, "
            f"снято {len(session.get('removed') or [])}, ошибок {session['errors']}")

        if MAX_CARDS and total["awakened"] >= MAX_CARDS:
            log(f"Достигнут лимит {MAX_CARDS} карт за запуск.")
            break
        if should_stop and should_stop():
            log("Пробуждение остановлено пользователем.")
            break
        if not repeat:
            break
        if max_rounds and round_no >= max_rounds:
            log(f"Достигнут лимит {max_rounds} кругов.")
            break

        # дальше крутить есть смысл только если плохие карты реально вернулись в пул
        if session["awakened"] == 0:
            break
        if not session["candidates"] or not (session.get("removed") or []):
            log("Нечего переснимать — цикл завершён.")
            break

        if not open_awakening_page(page):
            break
        free, energy = current_energy(page)
        if free is None and energy is None:
            log("Не удалось прочитать остаток энергии — пробую ещё круг.")
            continue
        log(f"После круга осталось: бесплатных {free}, энергии {energy}")
        if (free or 0) <= 0 and (energy or 0) <= 0:
            log("Энергия пробуждения закончилась — цикл завершён.")
            break

    total["rounds"] = round_no
    if round_no == 0:
        return None

    print_awakening_summary(total)
    write_awakening_summary(total)
    return total


# =====================================================================
#                            СНЯТИЕ ПРОБУЖДЕНИЯ
# =====================================================================
def clear_unawaken_selection(page):
    try:
        button = page.locator("[data-unawaken-clear]").first
        if button.is_enabled():
            human_click(button)
    except Exception:
        pass


def cancel_unawaken_dialog(page):
    try:
        human_click(page.locator("[data-unawaken-cancel]").first)
    except Exception:
        pass


def _cards_by_id(cards):
    return {str(card["id"]): card for card in (cards or [])}


def _candidate_problem(page_card, candidate):
    """Причина, по которой карту нельзя снимать, или None."""
    if page_card["lock"]:
        return "карта заблокирована"
    if page_card["trade"]:
        return "карта выставлена на обмен"
    if UNAWAKEN_REQUIRE_MATCH and (
        page_card["atk"] != candidate.get("atk") or page_card["hp"] != candidate.get("hp")
    ):
        return (f"ATK/HP не совпали: на странице {page_card['atk']}/{page_card['hp']}, "
                f"в логе {candidate.get('atk')}/{candidate.get('hp')}")
    return None


def _select_batch(page, card_ids):
    """Выделяет карты на текущей странице, проверяя каждую."""
    for card_id in card_ids:
        selector = f'{UNAWAKEN_CONTAINER} .card-filter-list__card[data-id="{card_id}"]'
        try:
            human_click(page.locator(selector).first)
        except Exception as exc:
            log("Не удалось нажать карту", card_id, "-", str(exc)[:120])
            return False
        try:
            page.wait_for_function(
                "id => {"
                f" const c = document.querySelector('{UNAWAKEN_CONTAINER} "
                ".card-filter-list__card[data-id=\"' + id + '\"]');"
                " return c && c.getAttribute('aria-checked') === 'true';"
                "}",
                arg=card_id,
                timeout=8000,
            )
        except Exception:
            log("Карта", card_id, "не отметилась как выбранная.")
            return False
    return True


def _confirm_and_remove(page, count):
    """Открывает подтверждение, ставит галочку и отправляет снятие."""
    submit = page.locator("[data-unawaken-submit]").first
    try:
        if not submit.is_enabled():
            return False, "кнопка «Снять пробуждение» недоступна"
        human_click(submit)
        page.wait_for_function(
            "() => { const d = document.querySelector('dialog[data-unawaken-confirm]');"
            " return d && d.open; }",
            timeout=10000,
        )
    except Exception as exc:
        return False, f"окно подтверждения не открылось: {str(exc)[:100]}"

    try:
        confirm_text = page.locator("[data-unawaken-confirm-count]").first.inner_text()
    except Exception:
        confirm_text = ""
    digits = re.search(r"\d+", confirm_text or "")
    if not digits or int(digits.group(0)) != count:
        cancel_unawaken_dialog(page)
        return False, f"в окне подтверждения неверное количество: {confirm_text!r}"

    try:
        understand = page.locator("[data-unawaken-understand]").first
        human_click(understand)
        if not understand.is_checked():
            human_click(understand)
        if not understand.is_checked():
            cancel_unawaken_dialog(page)
            return False, "не удалось отметить чекбокс «Понимаю...»"

        accept = page.locator("[data-unawaken-accept]").first
        for _ in range(20):
            if accept.is_enabled():
                break
            time.sleep(0.25)
        if not accept.is_enabled():
            cancel_unawaken_dialog(page)
            return False, "кнопка «Подтвердить снятие» осталась недоступной"

        with page.expect_response(
            lambda r: (r.request.method == "POST"
                       and r.url.split("?")[0].rstrip("/").endswith("/battle/unawaken")),
            timeout=40000,
        ) as response_info:
            human_click(accept)
        response = response_info.value
    except Exception as exc:
        cancel_unawaken_dialog(page)
        return False, f"снятие не подтверждено: {str(exc)[:120]}"

    body = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            body = data.get("message") or ""
    except Exception:
        try:
            body = response.text()[:200]
        except Exception:
            body = ""
    if response.status != 200:
        return False, f"HTTP {response.status}: {body[:120]}"
    return True, body or "ok"


def _scan_ids(page, ids):
    """Возвращает id из списка, которые нашлись в пробуждённых (по всем страницам)."""
    target = {str(i) for i in ids}
    found = set()
    for _ in range(MAX_PAGES):
        state = read_unawaken_state(page)
        for card in state.get("cards") or []:
            if str(card["id"]) in target:
                found.add(str(card["id"]))
        if not pagination(page, UNAWAKEN_CONTAINER, UNAWAKEN_CARDS).get("hasNext"):
            break
        if not turn_next_page(page, UNAWAKEN_CONTAINER, UNAWAKEN_CARDS):
            break
    return found


def _collect_batch(page, pending):
    """Ищет страницу с подходящими картами. Возвращает (batch, [(candidate, reason)])."""
    dropped = []
    dropped_ids = set()
    for _ in range(MAX_PAGES):
        cards = _cards_by_id((read_unawaken_state(page).get("cards")))
        for candidate in pending:
            card_id = str(candidate["id"])
            if card_id in dropped_ids or card_id not in cards:
                continue
            reason = _candidate_problem(cards[card_id], candidate)
            if reason:
                dropped.append((candidate, reason))
                dropped_ids.add(card_id)

        present = [c for c in pending
                   if str(c["id"]) not in dropped_ids and str(c["id"]) in cards]
        if present:
            return present, dropped

        if not pagination(page, UNAWAKEN_CONTAINER, UNAWAKEN_CARDS).get("hasNext"):
            break
        if not turn_next_page(page, UNAWAKEN_CONTAINER, UNAWAKEN_CARDS):
            break
    return [], dropped


def remove_awakenings(page, candidates, session=None, interactive=True):
    """Снимает пробуждение батчами: только переданные карты, с проверками."""
    if not candidates:
        return

    if not UNAWAKEN_ENABLED or UNAWAKEN_MODE == "off":
        log("Снятие пробуждения отключено в конфиге — карты остаются в очереди.")
        for card in candidates:
            queue_awaken_failed(card, "снятие отключено в конфиге")
        return

    pending = [dict(card) for card in candidates]
    if UNAWAKEN_MAX_PER_RUN and len(pending) > UNAWAKEN_MAX_PER_RUN:
        for card in pending[UNAWAKEN_MAX_PER_RUN:]:
            queue_awaken_failed(card, "лимит снятий за запуск")
        pending = pending[:UNAWAKEN_MAX_PER_RUN]

    log(f"Под снятие {len(pending)} карт(ы):")
    for card in pending:
        log(f"  {card['id']} | ранг {card.get('rank')} | ATK {card.get('atk')} | "
            f"HP {card.get('hp')} | CRIT {card.get('crit')}% | {card.get('seal') or 'без печати'}")

    if interactive and UNAWAKEN_MODE == "confirm":
        try:
            answer = input(
                f"Снять пробуждение с {len(pending)} карт? Напиши СНЯТЬ: "
            ).strip().upper()
        except (KeyboardInterrupt, EOFError):
            answer = ""
        if answer != "СНЯТЬ":
            log("Снятие отменено пользователем, карты остаются в очереди.")
            return

    removed, failed = [], []
    guard = 0

    while pending:
        guard += 1
        if guard > len(pending) + 10:
            for card in pending:
                failed.append(card)
                queue_awaken_failed(card, "снятие зациклилось")
            pending.clear()
            break

        if not open_unawaken_page(page):
            for card in pending:
                failed.append(card)
                queue_awaken_failed(card, "страница снятия недоступна")
            pending.clear()
            break

        batch, dropped = _collect_batch(page, pending)
        for card, reason in dropped:
            failed.append(card)
            queue_awaken_failed(card, reason)
            log(f"  Пропуск {card['id']}: {reason}")
            pending = [c for c in pending if str(c["id"]) != str(card["id"])]

        if not batch:
            for card in pending:
                failed.append(card)
                queue_awaken_failed(card, "не найдена на странице снятия")
                log(f"  Пропуск {card['id']}: не найдена на странице снятия")
            pending.clear()
            break

        batch = batch[:UNAWAKEN_BATCH]
        batch_ids = [str(card["id"]) for card in batch]

        if not _select_batch(page, batch_ids):
            clear_unawaken_selection(page)
            for card in batch:
                failed.append(card)
                queue_awaken_failed(card, "не удалось выделить карту")
            pending = [c for c in pending if str(c["id"]) not in set(batch_ids)]
            continue

        state = read_unawaken_state(page)
        selected = {str(c["id"]) for c in state.get("cards") or [] if c.get("checked")}
        if selected != set(batch_ids) or state.get("selectedCount") != len(batch_ids):
            log(f"Выбрано {len(selected)} карт вместо {len(batch_ids)} — отменяю батч.")
            clear_unawaken_selection(page)
            for card in batch:
                failed.append(card)
                queue_awaken_failed(card, "выделение сбилось")
            pending = [c for c in pending if str(c["id"]) not in set(batch_ids)]
            continue

        ok, message = _confirm_and_remove(page, len(batch_ids))
        log(f"Батч из {len(batch_ids)} карт: {'принят' if ok else 'отклонён'} | {message}")

        if not ok:
            for card in batch:
                failed.append(card)
                queue_awaken_failed(card, message)
            pending = [c for c in pending if str(c["id"]) not in set(batch_ids)]
            continue

        time.sleep(random.uniform(1.0, 2.0))
        still = set()
        try:
            if open_unawaken_page(page):
                still = _scan_ids(page, batch_ids)
        except Exception as exc:
            log("Не удалось проверить результат снятия:", str(exc)[:120])

        for card in batch:
            card_id = str(card["id"])
            if card_id in still:
                failed.append(card)
                queue_awaken_failed(card, "осталась в списке пробуждённых")
                log(f"  Не снялась: {card_id}")
            else:
                removed.append(card)
                drop_from_awaken_queue(card_id)
                awaken_event({
                    "event": "unawaken",
                    "card_user_id": card_id,
                    "rank": card.get("rank"),
                    "atk": card.get("atk"),
                    "hp": card.get("hp"),
                    "message": message,
                })
                log(f"  СНЯТО: {card_id}")

        pending = [c for c in pending if str(c["id"]) not in set(batch_ids)]
        time.sleep(random.uniform(*UNAWAKEN_PAUSE))

    if session is not None:
        session["removed"] = removed
        session["remove_failed"] = failed

    log(f"Снятие: успешно {len(removed)} из {len(candidates)}"
        + (f", не удалось {len(failed)} — они в {_queue_file().name}" if failed else ""))


# =====================================================================
#                        СВОДКА, ЖУРНАЛ, ДИАГНОСТИКА
# =====================================================================
def print_awakening_summary(session):
    print("\n========== ИТОГИ ПРОБУЖДЕНИЯ ==========")
    if session.get("rounds"):
        print(f"Кругов: {session['rounds']}")
    print(f"Пробуждено карт: {session['awakened']}")
    print(f"Оставлено: {session['kept']} | на снятие: {session['needs_removal']} | "
          f"без статов: {session['unknown']} | ошибок: {session['errors']}")
    candidates = session["candidates"]
    for card in candidates[:10]:
        print(f"  {card['id']} | {card['rank']} | ATK {card['atk']} | HP {card['hp']} | "
              f"CRIT {card['crit']}% | {card['seal'] or 'без печати'}")
    if len(candidates) > 10:
        print(f"  ... и ещё {len(candidates) - 10} карт")
    removed = session.get("removed") or []
    failed = session.get("remove_failed") or []
    if removed or failed:
        print(f"Снято пробуждение: {len(removed)} | не удалось: {len(failed)}")
        if failed:
            print(f"  Неудачные карты лежат в {_queue_file().name}")
    print("=======================================")


def write_awakening_summary(session):
    data = {
        "finished": datetime.now().isoformat(timespec="seconds"),
        "started": session.get("started"),
        "rounds": session.get("rounds", 1),
        "awakened": session.get("awakened", 0),
        "kept": session.get("kept", 0),
        "needs_removal": session.get("needs_removal", 0),
        "unknown": session.get("unknown", 0),
        "errors": session.get("errors", 0),
        "skipped": session.get("skipped", 0),
        "candidates": session.get("candidates") or [],
        "removed": [c.get("id") for c in (session.get("removed") or [])],
        "remove_failed": [c.get("id") for c in (session.get("remove_failed") or [])],
    }
    atomic_write_json(_summary_file(), data)


def show_awakening_journal(limit=20):
    journal = _journal()
    if not journal.exists():
        print(f"Журнал {journal.name} ещё не создан.")
        return
    lines = journal.read_text(encoding="utf-8").splitlines()
    print(f"\nПоследние {min(limit, len(lines))} событий {journal.name}:")
    for line in lines[-limit:]:
        try:
            event = json.loads(line)
        except Exception:
            print("  " + line.strip()[:160])
            continue
        stamp = str(event.get("time", ""))[11:19]
        if event.get("event") == "unawaken":
            print(f"  {stamp} снято   {event.get('card_user_id')} | "
                  f"ATK {event.get('atk')} | HP {event.get('hp')} | {event.get('message') or ''}")
        else:
            print(f"  {stamp} пробужд. {event.get('card_user_id')} | ранг {event.get('rank')} | "
                  f"ATK {event.get('atk')} | HP {event.get('hp')} | "
                  f"CRIT {event.get('crit')}% | {event.get('verdict')}")
    queue = load_awaken_queue()
    print(f"В очереди на снятие: {len(queue)}")
    for card in queue:
        print(f"  {card.get('id')} | ATK {card.get('atk')} | HP {card.get('hp')} | "
              f"{card.get('reason')}")


def run_awakening_diagnostics(page):
    """Ничего не меняет: собирает состояние обеих страниц в файл."""
    log("Собираю диагностику страниц пробуждения и снятия...")
    report = [f"Диагностика Mangabuff — {datetime.now().isoformat(timespec='seconds')}"]
    for title, url in (("ПРОБУЖДЕНИЕ", AWAKENING_URL), ("СНЯТИЕ", UNAWAKEN_URL)):
        report.append("")
        report.append("=" * 70)
        report.append(f"{title} — {url}")
        status = open_page(page, url)
        report.append(f"HTTP: {status}")
        report.append(f"Авторизация: {is_logged_in(page)}")
        report.append(f"Заголовок: {page.title()}")
        try:
            info = page.evaluate(AWAKEN_DIAG_JS)
            report.append(f"Контейнер: {info.get('rootClass')}")
            report.append("data-атрибуты контейнера: "
                          + json.dumps(info.get("rootData") or {}, ensure_ascii=False))
            report.append(f"Карточек в списке: {info.get('cardsCount')}")
            for index, sample in enumerate(info.get("sample") or [], 1):
                report.append(f"  карта {index}: " + json.dumps(sample, ensure_ascii=False))
            report.append("Кнопки и счётчики:")
            for control in info.get("controls") or []:
                report.append("  " + json.dumps(control, ensure_ascii=False))
            report.append("Текст страницы (фрагмент):")
            report.append(str(info.get("text") or ""))
        except Exception as exc:
            report.append(f"Ошибка разбора: {exc}")
    try:
        diag = _diag_file()
        diag.write_text("\n".join(report), encoding="utf-8")
        log(f"Диагностика сохранена в {diag.name}")
    except Exception as exc:
        log("Не удалось записать диагностику:", str(exc)[:120])
