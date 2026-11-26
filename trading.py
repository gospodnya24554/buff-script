"""Торговля: проверка лотов, закупка, выставление и посты на /auctions."""

import json
import os
import random
import re
import time
from datetime import datetime

from common import BASE, goto, human_click, log, open_page, to_number, user_path
from config import CFG as cfg, PROJECT_DIR

try:
    from phrases import PHRASES
except ImportError:
    PHRASES = ["фраза 1", "фраза 2", "фраза 3"]
    print("Файл phrases.py не найден, использую заглушки.")

PHRASES = list(dict.fromkeys(PHRASES))

STATE_FILE = str(PROJECT_DIR / "lots.json")

DRY_RUN = cfg.trading.dry_run
BUYING_ENABLED = cfg.trading.buying_enabled
MAX_ACTIVE = cfg.trading.max_active
FILL_TO = cfg.trading.fill_to
SALES_PER_CYCLE = cfg.trading.sales_per_cycle
BUYS_PER_CYCLE = cfg.trading.buys_per_cycle
START_CREDIT = cfg.trading.start_credit
MAX_PAGES = cfg.trading.max_pages
MAX_CARDS_PER_PASS = cfg.trading.max_cards_per_pass
SYNC_INTERVAL = (cfg.trading.sync_interval_min, cfg.trading.sync_interval_max)
RESCAN_PAUSE = (cfg.trading.rescan_pause_min, cfg.trading.rescan_pause_max)
DRY_PAUSE = (cfg.trading.dry_pause_min, cfg.trading.dry_pause_max)

STRATEGIES = {name: dict(values) for name, values in cfg.trading.strategies.items()}
LEGACY_PRICES = {str(k): str(v) for k, v in (cfg.trading.legacy_prices or {}).items()}

OTHER = "OTHER"

SECTION_TITLES = {
    "X": "Продаю свои Х карты по 8S:",
    "INV": "Продаю ивентные карты ценой 1-2s за 10C:",
    OTHER: "Ещё продаю:",
}
PUBLISH_OTHER = cfg.trading.publish_other
STAT_LABELS = {"X": "Х", "INV": "ивент", OTHER: "прочих"}
STATS_EVERY_SYNC = cfg.trading.stats_every_sync

COMMENTS_ENABLED = cfg.trading.comments_enabled
FIRST_POST_DELAY = (cfg.trading.first_post_delay_min, cfg.trading.first_post_delay_max)
COMMENT_MIN = cfg.trading.comment_min
COMMENT_MAX = cfg.trading.comment_max
TYPE_DELAY = (cfg.trading.type_delay_min, cfg.trading.type_delay_max)
RECENT_PHRASES = cfg.trading.recent_phrases


SELLERS_JS = """
() => Array.from(document.querySelectorAll('a.market-sellers__item')).map(a => {
    const q = s => { const e = a.querySelector(s); return e ? e.textContent.trim() : ''; };
    return {
        href: a.getAttribute('href'),
        price: q('.market-sellers__price-value'),
        rank: q('.market-sellers__price-rank')
    };
})
"""

IDS_JS = """
() => Array.from(document.querySelectorAll('.manga-cards__item-wrapper[data-id]'))
        .map(e => e.getAttribute('data-id'))
"""

PRICE_JS = """
() => {
    const t = s => { const e = document.querySelector(s); return e ? e.textContent.trim() : ''; };
    return {
        price: t('.market-show__user-cards span'),
        rank: t('.market-show__user-cards-rank'),
        placed: t('.card-pool__stats-number')
    };
}
"""

MY_LOTS_JS = """
() => {
    const ok = document.body.classList.contains('isAuth')
               && !!document.querySelector('a[href*="market?rank="]');
    const items = Array.from(document.querySelectorAll(
        '.market-list__cards--my .manga-cards__item-wrapper[data-id]')).map(w => {
        const b = w.querySelector('.market-list__cards-button');
        return {id: w.getAttribute('data-id'), price: b ? b.textContent.trim() : ''};
    });
    return {ok: ok, items: items};
}
"""

POST_JS = """
async ({url, fields}) => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    const csrf = meta ? meta.content : '';
    const r = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-CSRF-TOKEN': csrf,
            'X-Requested-With': 'XMLHttpRequest',
            'Accept': '*/*'
        },
        body: new URLSearchParams(fields)
    });
    const t = await r.text();
    return {status: r.status, text: t.slice(0, 800)};
}
"""

def new_stats():
    return {"sold": {}, "received": {}, "bought": {}, "spent": {}}


state = {
    "lots": {},            # номер лота -> {"strategy", "price", "added", "source"}
    "credit": START_CREDIT,    # накопленные подтверждённые продажи
    "batch_left": 0,       # сколько покупок осталось в текущем цикле
    "unsold": [],          # купленные, но ещё не выставленные карты
    "published_ids": [],   # список лотов в последнем опубликованном посте
    "stats": new_stats(),  # итоги торговли за всё время
}
session_trade = new_stats()    # итоги торговли за текущую сессию
runtime = {"fails": 0, "blocked": False, "next_comment": 0.0, "next_scan": 0.0}
recent_phrases = []
ws_sent = []               # последние сообщения, отправленные страницей по websocket

def _state_file():
    return user_path("lots.json")


def save_state():
    path = _state_file()
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def ensure_stats():
    base = new_stats()
    st = state.get("stats")
    if not isinstance(st, dict):
        state["stats"] = base
        return
    for k in base:
        if not isinstance(st.get(k), dict):
            st[k] = {}


def load_state():
    path = _state_file()
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for k in state:
                if k in data:
                    state[k] = data[k]
            log("Состояние загружено из", path.name)
        except Exception as e:
            log("Не удалось прочитать", path.name, "-", str(e)[:100])
    ensure_stats()
    if not path.exists():
        save_state()


def on_ws(ws):
    def rec(payload):
        ws_sent.append(str(payload)[:200])
        del ws_sent[:-100]
    ws.on("framesent", rec)


def get_card_ids(page):
    try:
        page.wait_for_selector(".market-item", timeout=10000)
    except Exception:
        return []
    seen, result = set(), []
    for i in page.evaluate(IDS_JS):
        if i and i not in seen:
            seen.add(i)
            result.append(i)
    return result


def price_key(price_text):
    """'8 S' -> '8S'. Если цену не разобрать, возвращает пустую строку."""
    m = re.search(r"(\d+)\s*([A-Za-z])", price_text or "")
    return f"{m.group(1)}{m.group(2).upper()}" if m else ""


def strategy_for_price(price_text):
    """Раздел определяется по точной цене. Неизвестная цена -> OTHER (а не Х-карты)."""
    key = price_key(price_text)
    if key:
        for name, st in STRATEGIES.items():
            if key == f"{st['sell_value']}{st['sell_rank']}".upper():
                return name
        if key in LEGACY_PRICES:
            return LEGACY_PRICES[key]
    return OTHER


def register_lot(lot_id, name, price_text, source):
    state["lots"][str(lot_id)] = {
        "strategy": name, "price": price_text,
        "added": datetime.now().isoformat(timespec="seconds"), "source": source,
    }


def active_count(name):
    return sum(1 for l in state["lots"].values() if l["strategy"] == name)


_stop_check = None


def should_stop():
    return bool(_stop_check and _stop_check())


def pause(page, seconds):
    """Пауза, во время которой бот не забывает про публикацию постов."""
    end = time.time() + seconds
    while True:
        if should_stop():
            return
        maybe_publish(page)
        left = end - time.time()
        if left <= 0:
            break
        time.sleep(min(5, left))


# ---------- итоги торговли ----------
def _add(d, key, n):
    d[key] = d.get(key, 0) + n


def record_sale(info):
    """Подтверждённая продажа лота: считаем проданное и полученную цену."""
    m = re.search(r"(\d+)\s*([A-Za-z])", info.get("price", "") or "")
    for stats in (state["stats"], session_trade):
        _add(stats["sold"], info.get("strategy", OTHER), 1)
        if m:
            _add(stats["received"], m.group(2).upper(), int(m.group(1)))


def record_purchase(name, price, rank):
    """Успешная закупка: считаем купленное и потраченную цену."""
    for stats in (state["stats"], session_trade):
        _add(stats["bought"], name, 1)
        _add(stats["spent"], str(rank).upper(), price)


def fmt_kinds(d):
    items = [f"{v} {STAT_LABELS.get(k, k)}" for k, v in d.items() if v]
    return ", ".join(items) if items else "-"


def fmt_money(d):
    items = [f"{v}{k}" for k, v in sorted(d.items()) if v]
    return ", ".join(items) if items else "-"


def fmt_balance(received, spent):
    keys = sorted(set(received) | set(spent))
    items = []
    for k in keys:
        diff = received.get(k, 0) - spent.get(k, 0)
        if diff:
            items.append(f"{k} {diff:+d}")
    return ", ".join(items) if items else "-"


def trade_summary_text(stats, title):
    return "\n".join([
        f"===== {title} =====",
        f"Продано: {fmt_kinds(stats['sold'])}",
        f"Получено: {fmt_money(stats['received'])}",
        f"Куплено: {fmt_kinds(stats['bought'])}",
        f"Потрачено на закупку: {fmt_money(stats['spent'])}",
        f"Баланс: {fmt_balance(stats['received'], stats['spent'])}",
    ])


def session_has_activity():
    return any(session_trade[k] for k in ("sold", "bought"))


def log_trade_summary(with_total=False):
    log("\n" + trade_summary_text(session_trade, "ИТОГИ ТОРГОВЛИ (сессия)"))
    if with_total:
        log("\n" + trade_summary_text(state["stats"], "ИТОГИ ТОРГОВЛИ (за всё время)"))


# ---------- проверка своих лотов и продаж ----------
def lot_sold_once(page, lot_id):
    """True = продан, False = ещё продаётся, None = не удалось проверить."""
    status = open_page(page, f"{BASE}/market/{lot_id}")
    if status == 0 or status >= 500 or status in (401, 403, 429):
        return None
    if status == 404:
        return True
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        return None
    if not page.evaluate("() => document.body.classList.contains('isAuth')"):
        return None
    return page.locator(".market-show__fill-cards-btn").count() == 0


def lot_confirmed_sold(page, lot_id):
    if lot_sold_once(page, lot_id) is not True:
        return False
    time.sleep(random.uniform(5, 8))
    return lot_sold_once(page, lot_id) is True


def sync_lots(page):
    status = open_page(page, BASE + "/market")
    if not status or status >= 400:
        log("Площадка недоступна (статус", status, "), проверку лотов пропускаю")
        return False
    try:
        page.wait_for_selector('a[href*="market?rank="]', timeout=15000)
    except Exception:
        log("Площадка не загрузилась, проверку лотов пропускаю")
        return False
    data = page.evaluate(MY_LOTS_JS)
    if not data["ok"]:
        log("Не вижу вход в аккаунт, проверку лотов пропускаю")
        return False

    mine = {it["id"]: it["price"] for it in data["items"]}
    changed = False

    for lot_id, price in mine.items():
        name = strategy_for_price(price)
        known = state["lots"].get(lot_id)
        if known is None:
            register_lot(lot_id, name, price, "sync")
            log("Найден мой лот:", f"{BASE}/market/{lot_id}", "|", price, "| раздел", name)
            changed = True
        elif known.get("source") == "sync" and (known["strategy"] != name or known["price"] != price):
            # лот, подтянутый со страницы: раздел только догадка, обновляем при каждой проверке
            known["strategy"] = name
            known["price"] = price
            log("Раздел лота обновлён:", f"{BASE}/market/{lot_id}", "|", price, "| раздел", name)
            changed = True

    for lot_id in list(state["lots"]):
        if lot_id in mine:
            continue
        if lot_confirmed_sold(page, lot_id):
            info = state["lots"].pop(lot_id)
            state["credit"] += 1
            record_sale(info)
            log("ПРОДАНО:", f"{BASE}/market/{lot_id}", "|", info["price"],
                "| счётчик продаж:", state["credit"])
            changed = True
        else:
            log("Лот пропал из списка, но продажа не подтверждена, считаю активным:", lot_id)

    log(f"Проверка лотов: на странице {len(mine)}, в учёте {len(state['lots'])}, "
        f"продаж в счётчике {state['credit']}/{SALES_PER_CYCLE}")
    if changed:
        save_state()
    if STATS_EVERY_SYNC and session_has_activity():
        log_trade_summary()
    return True


# ---------- покупка и выставление ----------
def buy_lot(page, lot_url, st, name):
    """Возвращает card_user_id, 'dry' (репетиция), 'skip' (лот не подошёл) или None (ошибка)."""
    if not goto(page, lot_url):
        return "skip"
    try:
        page.wait_for_selector(".market-show__fill-cards-btn", timeout=15000)
    except Exception:
        log("Лот недоступен (возможно, уже продан):", lot_url)
        return "skip"

    info = page.evaluate(PRICE_JS)
    price = to_number(info["price"])
    if info["rank"].upper() != st["pay_rank"].upper() or price is None or price > st["max_price"]:
        log("Пропуск, цена не подходит:", info["price"], info["rank"], lot_url)
        return "skip"

    if DRY_RUN:
        log(f"РЕПЕТИЦИЯ: купил бы за {price} {info['rank']}, потом выставил бы "
            f"за {st['sell_value']} {st['sell_rank']} |", lot_url)
        return "dry"

    try:
        page.wait_for_selector('.card-filter-form[data-card-filter-loaded="1"]', timeout=15000)
    except Exception:
        log("Список карт не загрузился за 15 сек")
    page.wait_for_timeout(random.randint(1200, 2200))

    ok = False
    for attempt in range(1, 4):
        placed = to_number(page.evaluate(PRICE_JS)["placed"])
        if placed == price:
            ok = True
            break
        btn = page.locator(".market-show__fill-cards-btn")
        log(f"Нажимаю «Вложить карты» (попытка {attempt}), сейчас вложено:", placed)
        human_click(btn)
        for _ in range(4):
            page.wait_for_timeout(1000)
            if to_number(page.evaluate(PRICE_JS)["placed"]) == price:
                ok = True
                break
        if ok:
            break

    if not ok:
        placed = to_number(page.evaluate(PRICE_JS)["placed"])
        log(f"Вложено {placed}, нужно {price}. Покупку не делаю:", lot_url)
        return None

    try:
        buy_btn = page.locator(".market-show__buy-item-btn")
        page.wait_for_timeout(random.randint(400, 1200))
        log("Нажимаю «Купить»")
        with page.expect_response(
            lambda r: "/buy" in r.url and r.request.method == "POST", timeout=15000
        ) as ri:
            human_click(buy_btn)
        resp = ri.value
        data = resp.json()
    except Exception as e:
        log("Ошибка при покупке:", str(e)[:150])
        return None

    card = data.get("card") if isinstance(data, dict) else None
    if resp.status == 200 and card and card.get("card_user_id"):
        log("КУПЛЕНО:", price, info["rank"], "| карта", card.get("name"),
            "| card_user_id", card["card_user_id"], "|", lot_url)
        record_purchase(name, price, info["rank"])
        return card["card_user_id"]

    log("Покупка не удалась. Статус", resp.status, "ответ:", str(data)[:300])
    return None


def sell_card(page, card_user_id, st):
    """Возвращает (успех, номер_лота_или_None)."""
    try:
        res = page.evaluate(POST_JS, {"url": "/market/", "fields": {
            "id": str(card_user_id), "rank": st["sell_rank"], "value": str(st["sell_value"]),
        }})
    except Exception as e:
        log("Ошибка выставления:", str(e)[:150])
        return False, None
    log("ВЫСТАВЛЕНО:", card_user_id, "за", st["sell_value"], st["sell_rank"],
        "| статус", res["status"], "| ответ:", res["text"])
    if res["status"] != 200:
        return False, None
    try:
        lot_id = json.loads(res["text"]).get("id")
    except Exception:
        lot_id = None
    return True, lot_id


def after_purchase(page, card_user_id, name):
    st = STRATEGIES[name]
    time.sleep(random.uniform(2, 5))
    ok, lot_id = sell_card(page, card_user_id, st)
    if ok:
        if lot_id:
            register_lot(lot_id, name, f"{st['sell_value']} {st['sell_rank']}", "bot")
            log("Новый лот:", f"{BASE}/market/{lot_id}")
        else:
            log("Лот создан, но номер в ответе не найден. Подтянется при проверке лотов.")
    else:
        state["unsold"].append({
            "card_user_id": card_user_id, "strategy": name,
            "bought": datetime.now().isoformat(timespec="seconds"),
        })
        log("Выставить не удалось. Карта сохранена в очередь на повторное выставление.")
    save_state()


def retry_unsold(page):
    for item in list(state["unsold"]):
        st = STRATEGIES[item["strategy"]]
        ok, lot_id = sell_card(page, item["card_user_id"], st)
        if ok:
            state["unsold"].remove(item)
            if lot_id:
                register_lot(lot_id, item["strategy"],
                             f"{st['sell_value']} {st['sell_rank']}", "retry")
            save_state()
            time.sleep(random.uniform(2, 5))


def find_and_buy(page, name):
    """Возвращает 'bought', 'dry', 'failed' или 'none'."""
    st = STRATEGIES[name]
    log(f"=== Поиск для раздела {name}: ранги {st['search_ranks']}, плачу до "
        f"{st['max_price']} {st['pay_rank']}, продаю за {st['sell_value']} {st['sell_rank']} ===")
    ranks = st["search_ranks"][:]
    random.shuffle(ranks)

    for rank in ranks:
        ids = []
        for n in range(1, MAX_PAGES + 1):
            if not goto(page, f"{BASE}/market?rank={rank}&page={n}"):
                break
            time.sleep(random.uniform(1.5, 3))   # здесь не публикуем: нужна эта страница
            new = [i for i in get_card_ids(page) if i not in ids]
            if not new:
                break
            ids.extend(new)
        log(f"Ранг {rank.upper()}: карт к просмотру {len(ids)}")

        for card_id in ids[:MAX_CARDS_PER_PASS]:
            maybe_publish(page)   # безопасно: дальше страница всё равно открывается заново
            if not goto(page, f"{BASE}/market/card/{card_id}"):
                continue
            try:
                page.wait_for_selector("a.market-sellers__item", timeout=8000)
            except Exception:
                continue

            candidates = []
            for lot in page.evaluate(SELLERS_JS):
                price = to_number(lot["price"])
                if (price is not None and lot["rank"].upper() == st["pay_rank"].upper()
                        and price <= st["max_price"]):
                    candidates.append(BASE + lot["href"])

            for lot_url in candidates:
                result = buy_lot(page, lot_url, st, name)
                if result == "skip":
                    continue
                if result is None:
                    runtime["fails"] += 1
                    if runtime["fails"] >= 3:
                        runtime["blocked"] = True
                        log("Три неудачные покупки подряд. Покупки остановлены, "
                            "проверка лотов и публикации продолжаются.")
                    return "failed"
                runtime["fails"] = 0
                if result == "dry":
                    return "dry"
                state["credit"] = max(0, state["credit"] - 1)
                state["batch_left"] = max(0, state["batch_left"] - 1)
                save_state()
                after_purchase(page, result, name)
                return "bought"
            time.sleep(random.uniform(2, 5))
    return "none"


def explain_wait():
    if time.time() < runtime.get("next_wait_log", 0):
        return
    runtime["next_wait_log"] = time.time() + 300
    log(f"Жду продаж: {state['credit']} из {SALES_PER_CYCLE} | "
        f"лотов {len(state['lots'])}/{MAX_ACTIVE} | карт в очереди на выставление {len(state['unsold'])}")


def buying_allowed():
    if runtime["blocked"]:
        explain_wait()
        return False
    occupied = len(state["lots"]) + len(state["unsold"])
    free = MAX_ACTIVE - occupied
    if free <= 0:
        explain_wait()
        return False
    if occupied < FILL_TO:
        return True
    if state["batch_left"] > 0:
        return True
    if state["credit"] >= SALES_PER_CYCLE:
        state["batch_left"] = min(BUYS_PER_CYCLE, state["credit"])
        save_state()
        log(f"Цикл закупки: до {state['batch_left']} покупок, свободных мест {free}")
        return True
    explain_wait()
    return False


# ---------- публикация (через настоящую форму сайта) ----------
def next_post_delay():
    return random.uniform(COMMENT_MIN, COMMENT_MAX)


def collect_sections():
    """Возвращает список (название_раздела, [строки со ссылками]). Пустые разделы не включаются."""
    sections = []
    for name, st in STRATEGIES.items():
        standard = f"{st['sell_value']}{st['sell_rank']}".upper()
        lines = []
        for lid, info in state["lots"].items():
            if info["strategy"] != name:
                continue
            line = f"{BASE}/market/{lid}"
            if price_key(info["price"]) != standard:
                line += f" — {info['price']}"
            lines.append(line)
        if lines:
            sections.append((name, lines))

    if PUBLISH_OTHER:
        lines = [f"{BASE}/market/{lid} — {info['price']}"
                 for lid, info in state["lots"].items() if info["strategy"] not in STRATEGIES]
        if lines:
            sections.append((OTHER, lines))
    return sections


def build_text(sections):
    parts = []
    if PHRASES:
        choices = [p for p in PHRASES if p not in recent_phrases] or PHRASES
        phrase = random.choice(choices)
        recent_phrases.append(phrase)
        del recent_phrases[:-RECENT_PHRASES]
        parts.append(phrase)
    for name, lines in sections:
        parts.append(SECTION_TITLES.get(name, name))
        parts.extend(lines)
    return "\n".join(parts)


def post_via_form(page, text):
    """Набирает текст в поле комментария на /auctions и нажимает кнопку отправки."""
    if "/auctions" not in page.url:
        if open_page(page, BASE + "/auctions") == 0:
            return False
    try:
        page.wait_for_selector("button.comments__send-btn", timeout=15000)
    except Exception:
        log("Кнопка отправки комментария не найдена на странице /auctions")
        return False
    if not page.evaluate("() => document.body.classList.contains('isAuth')"):
        log("Не вижу вход в аккаунт, публиковать не буду")
        return False

    btn = page.locator("button.comments__send-btn:visible").first
    area = btn.locator("xpath=ancestor::*[.//textarea][1]").locator("textarea").first
    human_click(area)
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")

    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line:
            page.keyboard.type(line, delay=random.randint(*TYPE_DELAY))
        if i < len(lines) - 1:
            page.keyboard.press("Shift+Enter")   # перенос строки без отправки

    if not area.input_value().strip():
        log("Текст в поле не появился, отправку отменяю")
        return False

    ws_sent.clear()
    page.wait_for_timeout(random.randint(500, 1500))
    try:
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.split("?")[0].rstrip("/").endswith("/comments"),
            timeout=20000,
        ) as ri:
            human_click(btn)
    except Exception as e:
        log("После нажатия кнопки ответ на /comments не пришёл:", str(e)[:150])
        return False

    resp = ri.value
    body = ""
    try:
        body = resp.text()
    except Exception:
        pass
    m = re.search(r'id=\\?["\']comment_(\d+)', body)
    comment_id = m.group(1) if m else "не найден"

    for _ in range(10):   # ждём, пока страница объявит комментарий в ленте
        if any("new-comment" in f for f in ws_sent):
            break
        page.wait_for_timeout(500)
    announced = any("new-comment" in f for f in ws_sent)
    log("Ответ на /comments:", resp.status, "| номер комментария:", comment_id,
        "| сообщение new-comment ушло:", announced)
    return resp.status == 200


def maybe_publish(page):
    if not COMMENTS_ENABLED or time.time() < runtime["next_comment"]:
        return

    sections = collect_sections()
    if not sections:
        if time.time() >= runtime.get("next_empty_log", 0):
            runtime["next_empty_log"] = time.time() + 300
            log("Пост пока не отправлен: нет лотов для публикации. Запрашиваю проверку лотов.")
        if time.time() - runtime.get("last_forced", 0) > 180:
            runtime["last_forced"] = time.time()
            runtime["force_sync"] = True
        return

    summary = ", ".join(f"{SECTION_TITLES.get(n, n)} {len(l)}" for n, l in sections)
    log("Разделы в посте:", summary)
    text = build_text(sections)

    if DRY_RUN:
        log("РЕПЕТИЦИЯ: опубликовал бы:\n" + text)
        runtime["next_comment"] = time.time() + next_post_delay()
        return

    try:
        ok = post_via_form(page, text)
    except Exception as e:
        log("Ошибка публикации через форму:", repr(e)[:200])
        ok = False

    if not ok:
        runtime["next_comment"] = time.time() + 120
        log("Публикация не удалась, повторю через 2 минуты")
        return

    log("ПОСТ ОТПРАВЛЕН. Текст:\n" + text)
    state["published_ids"] = sorted(state["lots"])
    save_state()
    delay = next_post_delay()
    runtime["next_comment"] = time.time() + delay
    log("Следующий пост через", int(delay), "сек")


def run_trading(page, stop_check=None):
    global _stop_check
    _stop_check = stop_check

    load_state()
    for k in session_trade:          # итоги сессии считаем с нуля при каждом входе в режим
        session_trade[k] = {}
    runtime.update({"fails": 0, "blocked": False, "next_scan": 0.0})
    runtime.pop("force_sync", None)

    mode = "РЕПЕТИЦИЯ" if DRY_RUN else ("ЗАКУПКА + ПОСТЫ" if BUYING_ENABLED else "ТОЛЬКО ПОСТЫ")
    log("Запуск торговли. Режим:", mode, "| лотов в учёте:", len(state["lots"]),
        "| счётчик продаж:", state["credit"])
    first = random.uniform(*FIRST_POST_DELAY)
    runtime["next_comment"] = time.time() + first
    log("Первый пост через", int(first), "сек (если в учёте будут лоты)")
    print("Остановить торговлю и вернуться в меню: Ctrl+C")

    next_sync = 0.0
    errors_in_row = 0
    try:
        while True:
            if should_stop():
                log("Торговля остановлена пользователем.")
                break
            try:
                if time.time() >= next_sync or runtime.pop("force_sync", False):
                    if sync_lots(page) and not DRY_RUN and BUYING_ENABLED:
                        retry_unsold(page)
                    next_sync = time.time() + random.uniform(*SYNC_INTERVAL)

                maybe_publish(page)

                if DRY_RUN:
                    for name in STRATEGIES:
                        find_and_buy(page, name)
                    wait = random.uniform(*DRY_PAUSE)
                    log("Круг репетиции закончен, следующий через", int(wait), "сек")
                    pause(page, wait)
                elif BUYING_ENABLED and buying_allowed() and time.time() >= runtime["next_scan"]:
                    order = sorted(STRATEGIES, key=active_count)
                    outcome = "none"
                    for name in order:
                        outcome = find_and_buy(page, name)
                        if outcome != "none":
                            break
                    if outcome == "none":
                        wait = random.uniform(*RESCAN_PAUSE)
                        runtime["next_scan"] = time.time() + wait
                        log("Подходящих лотов не нашлось, следующий поиск через", int(wait), "сек")
                    elif outcome == "bought":
                        pause(page, random.uniform(8, 20))
                else:
                    pause(page, random.uniform(15, 30))

                errors_in_row = 0
            except KeyboardInterrupt:
                raise
            except Exception as e:
                errors_in_row += 1
                log(f"Ошибка в круге ({errors_in_row}/10):", repr(e)[:300])
                if errors_in_row >= 10:
                    log("Слишком много ошибок подряд, останавливаю торговлю.")
                    break
                left = random.uniform(30, 60)
                while left > 0 and not should_stop():
                    time.sleep(min(3, left))
                    left -= 3
    except KeyboardInterrupt:
        log("Торговля остановлена вручную (Ctrl+C)")

    save_state()
    log_trade_summary(with_total=True)
