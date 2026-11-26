"""Чтение глав: ищем мангу с кучей глав и низким рейтингом, листаем, ловим дропы."""

import random
import re
import time
from datetime import datetime

import requests

from common import (BASE, atomic_write_json, human_click, log, open_page, read_json,
                     user_path)
from config import CFG as cfg, PROJECT_DIR

CATALOG_URL = BASE + "/types/manga"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
STATE_FILE = PROJECT_DIR / "reading_state.json"


def _state_file():
    return user_path("reading_state.json")

ITEM_RE = re.compile(
    r'<a href="(https://mangabuff\.ru/manga/[^"]+)" class="cards__item"[^>]*>(.*?)</a>',
    re.S)
RATING_RE = re.compile(r'cards__rating[^"]*"[^>]*>\s*([\d.]+)')
NAME_RE = re.compile(r'cards__name">\s*([^<]+)')
CHAPTERS_RE = re.compile(r'(\d[\d\s]*)\s*глав', re.I)
NEXT_JS = r"""
() => {
    const link = Array.from(document.querySelectorAll('a'))
        .find(a => /след\.?\s*глав/i.test(a.innerText || ''));
    return link ? link.getAttribute('href') : null;
}
"""
SCROLL_JS = r"""
async () => {
    const step = Math.max(400, Math.floor(window.innerHeight * 0.8));
    const height = document.body.scrollHeight;
    for (let y = 0; y < height; y += step) {
        window.scrollTo(0, y);
        await new Promise(r => setTimeout(r, 80));
    }
    window.scrollTo(0, height);
    return height;
}
"""
def close_banners(page):
    """Закрывает баннеры/модалки человеческим кликом (гаусс)."""
    for selector in ("[data-quest-banner-close]", ".modal__close", "[data-close]"):
        try:
            closer = page.locator(selector).first
            if closer.count() and closer.is_visible():
                human_click(closer)
        except Exception:
            continue


def _session():
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ru"})
    return session


_LAST_PAGE = None


def _catalog_items(session, page):
    for attempt in range(2):
        try:
            response = session.get(f"{CATALOG_URL}?sort=rating&page={page}", timeout=30)
        except requests.RequestException:
            time.sleep(1.5)
            continue
        if response.status_code != 200:
            time.sleep(1.5)
            continue
        items = []
        for match in ITEM_RE.finditer(response.text):
            url, body = match.group(1), match.group(2)
            rating_match = RATING_RE.search(body)
            name_match = NAME_RE.search(body)
            if not rating_match:
                continue
            try:
                rating = float(rating_match.group(1))
            except ValueError:
                continue
            items.append({
                "url": url,
                "name": (name_match.group(1).strip() if name_match else url.rsplit("/", 1)[-1]),
                "rating": rating,
            })
        time.sleep(0.2)
        return items
    return []


def _last_page(session, limit=300):
    """Двоичный поиск последней непустой страницы каталога (один раз за процесс)."""
    global _LAST_PAGE
    if _LAST_PAGE:
        return _LAST_PAGE
    low, high = 1, limit
    while low < high:
        middle = (low + high + 1) // 2
        if _catalog_items(session, middle):
            low = middle
        else:
            high = middle - 1
    _LAST_PAGE = low
    return low


def manga_info(session, url):
    """Возвращает {chapters, rating, first_chapter} или None."""
    try:
        response = session.get(url, timeout=30)
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    html = response.text

    slug = url.rstrip("/").rsplit("/", 1)[-1]
    links = re.findall(
        rf'href="(?:https?://mangabuff\.ru)?(/manga/{re.escape(slug)}/(\d+)/(\d+))"', html)
    if not links:
        return None

    unique = {link[0] for link in links}
    chapters = max(int(link[2]) for link in links)
    text_match = CHAPTERS_RE.search(html)
    if text_match:
        try:
            text_count = int(re.sub(r"\s", "", text_match.group(1)))
            if text_count > chapters:
                chapters = text_count
        except ValueError:
            pass

    first = min(unique, key=lambda link: (int(link.rsplit("/", 1)[-1]),
                                          int(link.split("/")[-2])))
    return {"chapters": chapters, "first_chapter": BASE + first,
            "slug": slug, "volume": first.split("/")[3]}


def find_candidates(min_chapters=None, max_rating=None, limit=3):
    """Ищет манги с большим числом глав и низким рейтингом."""
    min_chapters = int(min_chapters if min_chapters is not None else cfg.reading.min_chapters)
    max_rating = float(max_rating if max_rating is not None else cfg.reading.max_rating)

    session = _session()
    last = _last_page(session)
    log(f"Каталог: последняя страница {last}, смотрю низкие рейтинги")

    candidates = []
    for page in range(last, max(1, last - 25), -1):
        for item in _catalog_items(session, page):
            if 0 < item["rating"] <= max_rating:
                candidates.append(item)
        if len(candidates) >= 120:
            break

    candidates.sort(key=lambda item: item["rating"])

    found = []
    checked = 0
    for item in candidates:
        if checked >= 120:
            break
        checked += 1
        info = manga_info(session, item["url"])
        if not info or not info["chapters"]:
            continue
        found.append({**item, **info})
        if info["chapters"] >= min_chapters:
            log(f"Кандидат: {item['name']} | рейтинг {item['rating']} | глав {info['chapters']}")
        if sum(1 for entry in found if entry["chapters"] >= min_chapters) >= limit:
            break

    good = [entry for entry in found if entry["chapters"] >= min_chapters]
    if good:
        good.sort(key=lambda entry: entry["rating"])
        return good[:limit]

    # подходящих по числу глав мало — берём самые длинные из найденных
    if found:
        log(f"С {min_chapters}+ главами не нашлось, беру самые длинные")
        found.sort(key=lambda entry: -entry["chapters"])
        return found[:limit]
    return []


def next_chapter_url(page):
    try:
        href = page.evaluate(NEXT_JS)
    except Exception:
        return None
    if not href:
        return None
    return BASE + href if href.startswith("/") else href


def _drop_handler(drops):
    def on_response(response):
        if "/addHistory" not in response.url:
            return
        try:
            data = response.json()
        except Exception:
            return
        if not isinstance(data, dict) or not data:
            return
        if data.get("name") or data.get("image"):
            drop = {"type": "card", "name": data.get("name") or "карта",
                    "image": data.get("image")}
        elif data.get("token") or data.get("type"):
            drop = {"type": "event", "kind": data.get("type"), "token": data.get("token")}
        elif data.get("scroll") or data.get("rank"):
            drop = {"type": "scroll", "rank": data.get("rank")}
        else:
            drop = {"type": "unknown", "raw": str(data)[:120]}
        drops.append(drop)
        log(f"Дроп: {drop}")
    return on_response


def read_chapter(page, url, wait_seconds=None, should_stop=None):
    """Открывает главу, прокручивает и выжидает, чтобы ушёл /addHistory."""
    wait_seconds = float(wait_seconds if wait_seconds is not None else cfg.reading.wait_seconds)
    started = time.time()
    if open_page(page, url) == 0:
        return False
    page.wait_for_timeout(900)

    close_banners(page)

    try:
        page.evaluate(SCROLL_JS)
    except Exception:
        page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")

    while time.time() - started < wait_seconds:
        if should_stop and should_stop():
            return False
        time.sleep(0.5)

    # даём уйти /addHistory (уходит сразу после таймера на странице)
    page.wait_for_timeout(3500)
    return collect_event(page)


def collect_event(page):
    """Собирает выпавшие ивентовые награды: конфеты в один клик, мешок-тыкву в десять."""
    collected = 0
    deadline = time.time() + 12
    quiet_since = None
    while time.time() < deadline and collected < 8:
        clicked = False
        try:
            ball = page.locator(".event-gift-ball:not(.event-gift-ball--collected)").first
            if ball.count() and ball.is_visible():
                human_click(ball)
                collected += 1
                clicked = True
                page.wait_for_timeout(500)
        except Exception:
            clicked = False

        if not clicked:
            try:
                bag = page.locator(".event-bag").first
                if bag.count() and bag.is_visible():
                    for _ in range(12):
                        try:
                            human_click(bag)
                        except Exception:
                            break
                        page.wait_for_timeout(150)
                    collected += 1
                    clicked = True
                    page.wait_for_timeout(500)
            except Exception:
                clicked = False

        if clicked:
            quiet_since = None
            continue

        # ничего не видно: ждём пару секунд (награда появляется сразу после /addHistory)
        if collected:
            break
        if quiet_since is None:
            quiet_since = time.time()
        if time.time() - quiet_since > 3:
            break
        page.wait_for_timeout(400)

    if collected:
        log(f"Собрано ивентовых наград: {collected}")
    return collected


def chapter_key(url):
    parts = [part for part in url.rstrip("/").split("/") if part]
    if len(parts) >= 2 and parts[-1].isdigit() and parts[-2].isdigit():
        return f"{parts[-2]}/{parts[-1]}"
    return url


def _load_state():
    data = read_json(_state_file(), {})
    return data if isinstance(data, dict) else {}


def _mark_read(state, slug, url):
    entry = state.setdefault(slug, {})
    read = entry.setdefault("read", [])
    key = chapter_key(url)
    if key not in read:
        read.append(key)
    entry["updated"] = datetime.now().isoformat(timespec="seconds")


def manga_continue(page, manga_url):
    """Ссылка «Продолжить с N главы» со страницы манги (под логином)."""
    if open_page(page, manga_url) == 0:
        return None
    for _ in range(3):
        page.wait_for_timeout(1200)
        try:
            info = page.evaluate(r"""
            () => {
                const link = document.querySelector('a.read-btn');
                if (!link) return null;
                return {href: link.href, text: (link.innerText || '').replace(/\s+/g, ' ').trim()};
            }
            """)
        except Exception:
            info = None
        if info and info.get("href"):
            return info
    return None


def run_reader(page, min_chapters=None, max_rating=None, max_chapters=None,
               stop_on_card=None, should_stop=None, say=None):
    """Читает непрочитанные главы, пока не выпадет карта (или не упрётся в лимит)."""
    max_chapters = int(max_chapters if max_chapters is not None else cfg.reading.max_chapters)
    stop_on_card = bool(cfg.reading.stop_on_card if stop_on_card is None else stop_on_card)

    candidates = find_candidates(min_chapters, max_rating)
    if not candidates:
        return {"error": "не нашёл мангу с большим числом глав и низким рейтингом",
                "read": 0, "drops": [], "skipped": 0}

    state = _load_state()
    drops = []
    handler = _drop_handler(drops)
    page.on("response", handler)
    read = 0
    skipped = 0
    collected = 0
    manga_name = ""
    try:
        for candidate in candidates:
            if should_stop and should_stop():
                break
            manga_name = candidate["name"]
            slug = candidate["slug"]

            info = manga_continue(page, candidate["url"])
            url = candidate["first_chapter"]
            if info and info.get("href"):
                url = info["href"]
                log(f"Продолжаю: {info['text']}")

            read_set = set((state.get(slug) or {}).get("read") or [])
            log(f"Читаю «{candidate['name']}» ({candidate['chapters']} глав, "
                f"рейтинг {candidate['rating']}); прочитано ботом: {len(read_set)}")

            while url and read < max_chapters:
                if should_stop and should_stop():
                    break
                if chapter_key(url) in read_set:
                    skipped += 1
                    if skipped > 80:
                        log("Слишком много прочитанных подряд — перехожу к другой манге")
                        break
                    if open_page(page, url) == 0:
                        break
                    url = next_chapter_url(page)
                    continue

                log(f"Глава: {chapter_key(url)} (непрочитанная)")
                collected += read_chapter(page, url, should_stop=should_stop) or 0
                read += 1
                read_set.add(chapter_key(url))
                _mark_read(state, slug, url)
                atomic_write_json(_state_file(), state)
                if stop_on_card and any(drop["type"] == "card" for drop in drops):
                    break
                url = next_chapter_url(page)
                time.sleep(random.uniform(0.5, 1.5))
            if read >= max_chapters:
                break
            if stop_on_card and any(drop["type"] == "card" for drop in drops):
                break
    finally:
        try:
            page.remove_listener("response", handler)
        except Exception:
            pass

    return {"read": read, "drops": drops, "manga": manga_name, "error": None,
            "skipped": skipped, "collected": collected}


def reader_summary_text(result):
    if result.get("error"):
        return f"📖 Чтение: {result['error']}"
    drops = result.get("drops") or []
    lines = [f"📖 «{result.get('manga', '')}»: прочитано глав {result.get('read', 0)}"]
    if result.get("skipped"):
        lines.append(f"Пропущено уже прочитанных: {result['skipped']}")
    if result.get("collected"):
        lines.append(f"🎁 Собрано ивентовых: {result['collected']}")
    if drops:
        for drop in drops[:5]:
            if drop["type"] == "card":
                lines.append(f"🃏 Карта: {drop.get('name')}")
            elif drop["type"] == "event":
                lines.append(f"🎁 Ивент: {drop.get('kind')}")
            elif drop["type"] == "scroll":
                lines.append(f"📜 Свиток: {drop.get('rank')}")
            else:
                lines.append(f"❔ Дроп: {drop.get('raw')}")
    else:
        lines.append("Дропов не было.")
    return "\n".join(lines)
