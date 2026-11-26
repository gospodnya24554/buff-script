"""Баланс: календарь наград и просмотр рекламы."""

import sys
import time

from common import BASE, human_click, log, open_page

BALANCE_URL = BASE + "/balance"


def read_state(page):
    if open_page(page, BALANCE_URL) == 0:
        return None
    page.wait_for_timeout(1500)
    return page.evaluate(r"""
    () => {
        const txt = e => (e ? (e.innerText || '').replace(/\s+/g, ' ').trim() : '');
        const ads = document.querySelector('.user-quest__watch-ads-btn');
        const items = Array.from(document.querySelectorAll('.daily-rewards-item')).map(item => ({
            day: item.getAttribute('data-day'),
            text: txt(item).slice(0, 40),
            claimable: !!item.querySelector('.daily-rewards-item-exp--active')
        }));
        return {
            diamonds: txt(document.querySelector('.wallet-panel__balance, .wallet-panel__value')),
            adsWatched: ads ? Number(ads.getAttribute('data-count') || 0) : null,
            adsPresent: !!ads,
            calendar: items
        };
    }
    """)


def claim_calendar(page):
    """Забирает доступные награды календаря. Возвращает список результатов."""
    if open_page(page, BALANCE_URL) == 0:
        return [{"ok": False, "message": "страница баланса не открылась"}]
    page.wait_for_timeout(1500)

    # календарь лежит в модалке — открываем её
    try:
        opener = page.locator("[data-modal-trigger='daily-rewards-info']").first
        if opener.count():
            human_click(opener)
            page.wait_for_timeout(900)
    except Exception:
        pass

    results = []
    for _ in range(3):
        state = read_state(page)
        claimable = [item for item in (state or {}).get("calendar", []) if item.get("claimable")]
        if not claimable:
            break

        item = claimable[0]
        day = str(item.get("day") or "")
        try:
            with page.expect_response(
                lambda r: "/balance/claim/" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as info:
                page.evaluate(
                    "(day) => { const el = Array.from(document.querySelectorAll('.daily-rewards-item'))"
                    ".find(i => i.getAttribute('data-day') === day);"
                    " if (el) el.click(); }",
                    day,
                )
            response = info.value
        except Exception as exc:
            results.append({"ok": False, "day": day, "message": f"нет ответа: {str(exc)[:80]}"})
            break

        message = ""
        try:
            message = str(response.json().get("message") or "")
        except Exception:
            pass
        ok = response.status == 200
        results.append({"ok": ok, "day": day,
                        "message": message or f"ответ {response.status}"})
        if not ok:
            # дальше нет смысла: календарь закрыт целиком
            break
        page.wait_for_timeout(1000)

    if not results:
        return [{"ok": True, "day": "", "message": "нечего забирать"}]
    return results


def calendar_text(results):
    if not results:
        return "🎁 Календарь: нет данных."
    lines = []
    for item in results:
        mark = "✅" if item.get("ok") else "⚠️"
        day = f"день {item['day']}: " if item.get("day") else ""
        lines.append(f"{mark} {day}{item.get('message', '')}")
    return "🎁 Календарь\n" + "\n".join(lines)


def watch_ads(page, max_views=3, timeout=30000):
    """Пробует досмотреть рекламу. Возвращает (просмотров, сообщение)."""
    if open_page(page, BALANCE_URL) == 0:
        return 0, "страница баланса не открылась"
    page.wait_for_timeout(2000)

    button = page.locator(".user-quest__watch-ads-btn").first
    if not button.count():
        return 0, "кнопки рекламы нет"

    views = 0
    for _ in range(int(max_views)):
        try:
            watched = int(button.get_attribute("data-count") or 0)
        except Exception:
            watched = 0
        if watched >= 3:
            break
        try:
            with page.expect_response(
                lambda r: "/balance/ads" in r.url and r.request.method == "POST",
                timeout=timeout,
            ) as info:
                human_click(button)
            response = info.value
        except Exception:
            return views, ("рекламный ролик не выдался — Yandex не показывает "
                           "рекламу автоматизированному браузеру")
        if response.status != 200:
            return views, f"сервер ответил {response.status}"
        views += 1
        page.wait_for_timeout(1500)

    return views, "ok"
