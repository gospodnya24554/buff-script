"""Дневные дела: шахта, дейлики, квиз, кристаллы, комментарии."""

import json
import random
import re
import time
from datetime import datetime

import activities, awakening, balance, club, common, mine, quiz, reader
from common import BASE, human_click, log, open_page, user_path

AUCTION_URL = BASE + "/auctions"
MAX_COMMENTS = 13

# что можно отметить в «Автоработе»
PARTS = [
    ("mine", "🏔 Шахта"),
    ("dailies", "🎁 Дейлики"),
    ("quiz", "🧠 Квиз"),
    ("crystals", "💎 Кристаллы"),
    ("calendar", "🗓 Календарь"),
    ("ads", "📺 Реклама"),
    ("comments", "💬 Комментарии"),
    ("reading", "📖 Чтение"),
]
PART_KEYS = {key for key, _ in PARTS}
DEFAULT_PARTS = ["mine", "dailies", "quiz", "crystals", "calendar", "comments"]


def load_selected():
    data = common.read_json(user_path("autorun.json"), {})
    parts = data.get("parts") if isinstance(data, dict) else None
    if isinstance(parts, list):
        return [p for p in parts if p in PART_KEYS]
    return list(DEFAULT_PARTS)


def save_selected(parts):
    common.atomic_write_json(user_path("autorun.json"),
                             {"parts": [p for p in parts if p in PART_KEYS]})


def autorun_screen(parts):
    lines = ["🤖 Авторабота", "", "Что выполнить:"]
    for key, label in PARTS:
        lines.append(("✅ " if key in parts else "⬜ ") + label)
    lines.append("")
    lines.append("Жми пункт, чтобы включить или выключить, потом «🚀 Запустить».")
    return "\n".join(lines)


def autorun_keyboard(parts):
    rows = []
    pair = []
    for key, label in PARTS:
        mark = "✅" if key in parts else "⬜"
        pair.append((f"{mark} {label}", f"auto:t:{key}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([("🚀 Запустить", "auto:start")])
    rows.append([("Всё", "auto:all"), ("Ничего", "auto:none")])
    rows.append([("← Меню", "menu")])
    return rows


# =====================================================================
#                            КОММЕНТАРИИ
# =====================================================================
def load_comment_state():
    data = common.read_json(user_path("comments_state.json"), {})
    if not isinstance(data, dict):
        return {"date": "", "count": 0}
    return {"date": str(data.get("date") or ""), "count": int(data.get("count") or 0)}


def save_comment_state(state):
    common.atomic_write_json(user_path("comments_state.json"), state)


def comments_left(limit=MAX_COMMENTS):
    state = load_comment_state()
    today = datetime.now().strftime("%Y-%m-%d")
    if state["date"] != today:
        return limit, 0
    return max(0, limit - state["count"]), state["count"]


def bump_comments(count=1):
    state = load_comment_state()
    today = datetime.now().strftime("%Y-%m-%d")
    if state["date"] != today:
        state = {"date": today, "count": 0}
    state["count"] += count
    save_comment_state(state)
    return state["count"]


def load_phrases():
    """Фразы пользователя; по умолчанию — числа, как просил."""
    data = common.read_json(user_path("comments.json"), {})
    phrases = data.get("phrases") if isinstance(data, dict) else None
    if isinstance(phrases, list) and phrases:
        return [str(p) for p in phrases if str(p).strip()]
    return ["11111", "2222", "33333", "4444", "55555", "666666", "7777777",
            "88888888", "999999999", "10", "11", "12", "13"]


def save_phrases(phrases):
    common.atomic_write_json(user_path("comments.json"), {"phrases": phrases})


def post_comment(page, text):
    """Отправляет один комментарий на странице аукциона."""
    if open_page(page, AUCTION_URL) == 0:
        return False, "аукцион не открылся"
    page.wait_for_timeout(1500)

    form = page.locator(".comments__send-form").first
    if not form.count():
        return False, "форма комментария не найдена"

    try:
        page.fill(".comments__send-form textarea", text)
    except Exception as exc:
        return False, f"не заполнилась форма: {str(exc)[:80]}"

    try:
        with page.expect_response(
            lambda r: r.url.rstrip("/").endswith("/comments") and r.request.method == "POST",
            timeout=25000,
        ) as info:
            human_click(page.locator(".comments__send-btn").first)
        response = info.value
    except Exception as exc:
        return False, f"не отправилось: {str(exc)[:80]}"

    if response.status not in (200, 201):
        try:
            message = response.json().get("message") or ""
        except Exception:
            message = ""
        return False, message or f"сервер ответил {response.status}"
    return True, "ok"


def run_comments(page, limit=None, phrases=None, should_stop=None):
    """Пишет комментарии, пока не упрётся в дневной лимит."""
    limit = MAX_COMMENTS if limit is None else int(limit)
    phrases = phrases or load_phrases()
    left, done = comments_left(limit)
    if left <= 0:
        return {"posted": 0, "total": done, "limit": limit,
                "message": "дневной лимит уже выбран"}

    posted = 0
    for index in range(left):
        if should_stop and should_stop():
            break
        text = phrases[index % len(phrases)]
        ok, message = post_comment(page, text)
        if not ok:
            log("Комментарий не отправился:", message)
            break
        posted += 1
        total = bump_comments(1)
        log(f"Комментарий {total}/{limit}: {text}")
        time.sleep(random.uniform(2.5, 5.0))

    total = load_comment_state()["count"]
    return {"posted": posted, "total": total, "limit": limit, "message": ""}


def comments_text(result):
    if result.get("message"):
        return f"💬 Комментарии: {result['message']} ({result.get('total', 0)}/{result.get('limit')})"
    return (f"💬 Комментарии: +{result.get('posted', 0)} · "
            f"всего {result.get('total', 0)}/{result.get('limit')}")


# =====================================================================
#                             ДНЕВНОЙ ПЛАН
# =====================================================================
def run_daily_plan(page, should_stop=None, parts=None, quiz_count=10,
                   comments_limit=MAX_COMMENTS):
    parts = parts or list(DEFAULT_PARTS)
    done = []

    if "mine" in parts:
        mine.run_mine(page, interactive=False, should_stop=should_stop)
        done.append("🏔 шахта")

    if "dailies" in parts and not (should_stop and should_stop()):
        result = activities.run_daily(page)
        done.append("🎁 дейлики: " + activities.daily_summary_text(result).split("\n")[0])

    if "quiz" in parts and not (should_stop and should_stop()):
        result = quiz.run_quiz(page, quiz_count, should_stop=should_stop)
        done.append(f"🧠 квиз: {result.get('answered', 0)}")

    if "crystals" in parts and not (should_stop and should_stop()):
        ok, message = club.contribute_crystal(page, None)
        done.append("💎 " + message)

    if "calendar" in parts and not (should_stop and should_stop()):
        results = balance.claim_calendar(page)
        done.append(balance.calendar_text(results).replace("\n", " · "))

    if "ads" in parts and not (should_stop and should_stop()):
        views, message = balance.watch_ads(page, 1, timeout=20000)
        done.append(f"📺 реклама: {views} · {message}")

    if "comments" in parts and not (should_stop and should_stop()):
        result = run_comments(page, comments_limit, should_stop=should_stop)
        done.append(comments_text(result))

    if "reading" in parts and not (should_stop and should_stop()):
        result = reader.run_reader(page, should_stop=should_stop)
        done.append(reader.reader_summary_text(result).replace("\n", " · "))

    return done


def plan_text(done):
    if not done:
        return "🤖 Авторабота: ничего не выбрано."
    return "🤖 Авторабота — готово:\n" + "\n".join("• " + item for item in done)
