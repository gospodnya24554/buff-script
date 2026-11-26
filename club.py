"""Клуб: автовклад карт, очередь ручных вкладов и кристаллы."""

import re
import time

from common import (BASE, atomic_write_json, human_click, log, open_page, read_json,
                     user_path)
from config import CFG as cfg, PROJECT_DIR

CLUB_CACHE = PROJECT_DIR / "club_state.json"


def _cache_file():
    return user_path("club_state.json")

STATE_JS = r"""
() => {
    const txt = e => (e ? (e.innerText || '').replace(/\s+/g, ' ').trim() : '');
    const auto = document.querySelector('.club-autoboost');
    const crystals = document.querySelector('.club-crystals');
    const turn = document.querySelector('[data-club-card-turn]');
    const hq = document.querySelector('.club-hq__hero, .club-hq');
    const limitInput = auto ? auto.querySelector('.club-autoboost__limit-input') : null;
    const toggle = auto ? auto.querySelector('.club-autoboost-toggle__input') : null;
    return {
        header: hq ? txt(hq).slice(0, 300) : '',
        task: txt(document.querySelector('[class*=club-hq__task], [class*=club-task]')).slice(0, 200),
        auto: auto ? {
            enabled: toggle ? toggle.checked : false,
            limit: limitInput ? limitInput.value : null,
            text: txt(auto).slice(0, 300)
        } : null,
        crystals: crystals ? {
            text: txt(crystals).slice(0, 300),
            progress: txt(crystals.querySelector('.club-crystals__progress')),
            name: txt(crystals.querySelector('.club-crystals__name')),
            amount: txt(crystals.querySelector('.club-crystals__amount')),
            submit: !!crystals.querySelector('.club-crystals__submit'),
            submitDisabled: (() => {
                const b = crystals.querySelector('.club-crystals__submit');
                return b ? b.disabled : true;
            })()
        } : null,
        turn: turn ? {text: txt(turn).slice(0, 250)} : null,
        freeReplace: txt(document.querySelector('[class*=replace-count--free], .club-boost__replace-count--free')),
        paidReplace: txt(document.querySelector('[class*=replace-count--paid], .club-boost__replace-count--paid'))
    };
}
"""


def open_club(page):
    """Открывает страницу вкладов своего клуба. Возвращает URL или None."""
    url = find_club_url(page)
    if not url:
        log("Не нашёл клуб в профиле. Укажи club.url в конфиге.")
        return None
    boost_url = url.rstrip("/") + "/boost"
    if open_page(page, boost_url) == 0:
        return None
    try:
        page.wait_for_selector(".club-autoboost, .club-crystals", timeout=20000)
    except Exception:
        log("Страница вкладов клуба не загрузилась.")
        return None
    page.wait_for_timeout(800)
    return boost_url


def find_club_url(page):
    if cfg.club.url:
        return str(cfg.club.url).strip()
    cached = read_json(_cache_file(), {})
    if isinstance(cached, dict) and cached.get("url"):
        return cached["url"]

    # window.user_id живёт только на страницах сайта
    if not str(page.url).startswith(BASE):
        if open_page(page, BASE) == 0:
            return None
        page.wait_for_timeout(500)
    try:
        user_id = page.evaluate("() => window.user_id || null")
    except Exception:
        user_id = None
    if not user_id:
        log("Не смог определить свой профиль на странице.")
        return None
    if open_page(page, f"{BASE}/users/{user_id}") == 0:
        return None
    try:
        href = page.evaluate(
            "() => { const a = document.querySelector('.profile-info__club');"
            " return a ? a.getAttribute('href') : null; }")
    except Exception:
        href = None
    if not href:
        return None
    url = href if href.startswith("http") else BASE + href
    atomic_write_json(_cache_file(), {"url": url, "user_id": user_id})
    log(f"Клуб найден: {url}")
    return url


def read_state(page):
    try:
        return page.evaluate(STATE_JS)
    except Exception as exc:
        log("Не удалось прочитать состояние клуба:", str(exc)[:120])
        return None


def club_text(state):
    if not state:
        return "🏰 Клуб: не удалось прочитать состояние."
    lines = ["🏰 " + (state.get("header") or "Клуб")]
    if state.get("task"):
        lines.append(f"Задание: {state['task']}")
    auto = state.get("auto")
    if auto:
        lines.append(f"Автовклад: {'вкл' if auto['enabled'] else 'выкл'} · лимит {auto.get('limit')}")
    crystals = state.get("crystals")
    if crystals:
        lines.append(f"Кристаллы: {crystals.get('name') or '?'} · {crystals.get('amount') or ''} · "
                     f"{crystals.get('progress') or ''}")
    if state.get("turn"):
        lines.append(f"Очередь: {state['turn']['text']}")
    if state.get("freeReplace"):
        lines.append(f"Замены: бесплатные {state['freeReplace']}, платные {state.get('paidReplace')}")
    return "\n".join(lines)


def set_autoboost(page, enabled=True, limit=None):
    """Включает/выключает автовклад и при необходимости меняет лимит."""
    if not open_club(page):
        return False, "страница клуба не открылась"
    state = read_state(page)
    if not state or not state.get("auto"):
        return False, "блок автовклада не найден"

    if limit is not None and int(limit) != int(state["auto"].get("limit") or 0):
        if not state["auto"]["enabled"] and enabled:
            pass  # лимит включим после галочки
        else:
            try:
                page.fill(".club-autoboost__limit-input", str(int(limit)))
                page.locator(".club-autoboost__limit-input").press("Tab")
                page.wait_for_timeout(1500)
            except Exception as exc:
                return False, f"не удалось изменить лимит: {str(exc)[:80]}"

    current = state["auto"]["enabled"]
    if current != bool(enabled):
        switch = page.locator(".club-autoboost-toggle__switch").first
        if not switch.count():
            switch = page.locator(".club-autoboost-toggle").first
        try:
            with page.expect_response(
                lambda r: "autoboost/update" in r.url, timeout=15000
            ) as info:
                try:
                    human_click(switch)
                except Exception:
                    # чекбокс может быть скрыт стилизованным тумблером
                    page.evaluate(
                        "() => { const i = document.querySelector('.club-autoboost-toggle__input');"
                        " if (i) i.click(); }")
            response = info.value
            try:
                payload = response.json()
            except Exception:
                payload = {}
            if response.status != 200 or payload.get("status") != "success":
                return False, f"сервер ответил {response.status}: {payload.get('message', '')}"
        except Exception as exc:
            return False, f"не удалось переключить автовклад: {str(exc)[:100]}"
        page.wait_for_timeout(800)

    if limit is not None and enabled:
        state = read_state(page)
        if state and state.get("auto") and int(state["auto"].get("limit") or 0) != int(limit):
            try:
                page.fill(".club-autoboost__limit-input", str(int(limit)))
                page.locator(".club-autoboost__limit-input").press("Tab")
                page.wait_for_timeout(1500)
            except Exception:
                pass

    state = read_state(page)
    if state and state.get("auto"):
        now = "вкл" if state["auto"]["enabled"] else "выкл"
        return True, f"автовклад {now}, лимит {state['auto'].get('limit')}"
    return True, "настройки отправлены"


def _parse_progress(text):
    """«Сегодня 3 / 10» -> (3, 10)."""
    match = re.search(r"(\d+)\s*/\s*(\d+)", text or "")
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


def _replace_crystal(page):
    """Меняет требуемый кристалл на тот, что есть (кнопка «Заменить»)."""
    button = page.locator(".club-crystals__replace").first
    if not button.count():
        return False
    try:
        if button.is_disabled():
            return False
    except Exception:
        pass
    try:
        with page.expect_response(
            lambda r: "crystal-contribution/replace" in r.url and r.request.method == "POST",
            timeout=15000,
        ) as info:
            human_click(button)
        response = info.value
        page.wait_for_timeout(900)
        return response.status == 200
    except Exception as exc:
        log("Замена кристалла не удалась:", str(exc)[:120])
        return False


def contribute_crystal(page, count=None):
    """Вносит кристаллы: count=None — пока не упрётся в дневной лимит."""
    if not open_club(page):
        return False, "страница клуба не открылась"
    state = read_state(page)
    if not (state or {}).get("crystals"):
        return False, "блок кристаллов не найден"

    done = 0
    limit_hit = False
    tries = 0
    while tries < 40:
        tries += 1
        state = read_state(page)
        crystals = (state or {}).get("crystals") or {}
        used, total = _parse_progress(crystals.get("progress"))
        if total is not None and used is not None and used >= total:
            limit_hit = True
            break
        if count and done >= int(count):
            break
        if not crystals.get("submit"):
            break
        if crystals.get("submitDisabled"):
            if not _replace_crystal(page):
                break
            continue
        try:
            with page.expect_response(
                lambda r: "crystal-contribution" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as info:
                human_click(page.locator(".club-crystals__submit").first)
            response = info.value
            if response.status != 200:
                break
            done += 1
            page.wait_for_timeout(1100)
        except Exception as exc:
            log("Кристалл не внёсся:", str(exc)[:120])
            break

    state = read_state(page)
    progress = ((state or {}).get("crystals") or {}).get("progress") or ""
    tail = " · лимит на сегодня выбран" if limit_hit else ""
    return done > 0, f"внесено кристаллов: {done} · {progress}{tail}"


def run_club(page, autoboost=None, limit=None, crystals=None):
    """Наводит порядок в клубе: автовклад + кристаллы. Возвращает сводку."""
    autoboost = bool(cfg.club.autoboost if autoboost is None else autoboost)
    limit = int(cfg.club.autoboost_limit if limit is None else limit)
    crystals = int(cfg.club.crystals_per_run if crystals is None else crystals)

    result = {"autoboost": None, "crystals": None, "error": None}
    if not open_club(page):
        result["error"] = "клуб не открылся"
        return result

    ok, message = set_autoboost(page, enabled=autoboost, limit=limit)
    result["autoboost"] = ("✅ " if ok else "⚠️ ") + message

    # 0 = сливать все кристаллы, пока не упрёмся в дневной лимит
    ok, message = contribute_crystal(page, crystals if crystals > 0 else None)
    result["crystals"] = ("✅ " if ok else "⚠️ ") + message

    return result


def club_summary_text(result):
    lines = []
    if result.get("autoboost"):
        lines.append(result["autoboost"])
    if result.get("crystals"):
        lines.append(result["crystals"])
    if result.get("error"):
        lines.append("⚠️ " + result["error"])
    return "\n".join(lines) or "🏰 Клуб: без изменений."
