"""Общие вещи: журнал с ротацией, работа со страницей, блокировка второго запуска."""

import atexit
import json
import os
import random
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from config import CFG as cfg, PROJECT_DIR

import ui

BASE = "https://mangabuff.ru"
HOME_URL = BASE + "/"
MINE_URL = BASE + "/mine"
BATTLE_URL = BASE + "/battle"

LOG_FILE = PROJECT_DIR / cfg.log.file
LOCK_FILE = PROJECT_DIR / ".bot.lock"

RETRY_PAUSE = (cfg.battles.retry_pause_min, cfg.battles.retry_pause_max)

# У каждого потока-воркера своя папка данных: параллельные пользователи
# не должны писать в чужие файлы.
_thread_data = threading.local()


def set_data_dir(path):
    """Привязывает текущий поток к папке данных пользователя."""
    base = Path(path)
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    _thread_data.dir = base
    _thread_data.log = base / LOG_FILE.name


def data_dir():
    return getattr(_thread_data, "dir", None)


def user_path(name):
    """Путь к файлу состояния: у воркера — в папке его пользователя."""
    base = getattr(_thread_data, "dir", None)
    return (base / name) if base else (PROJECT_DIR / name)


def _log_file():
    return getattr(_thread_data, "log", LOG_FILE)


# Консоль Windows не умеет часть символов (стрелки, эмодзи) — не даём print упасть.
try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass


# =====================================================================
#                              ЖУРНАЛ
# =====================================================================
def _rotate_log():
    """bot_log.txt -> bot_log.1.txt -> bot_log.2.txt ... (сколько задано в конфиге)."""
    path = _log_file()
    try:
        limit = int(float(cfg.log.max_mb) * 1024 * 1024)
        if limit <= 0 or not path.exists() or path.stat().st_size < limit:
            return
        keep = max(0, int(cfg.log.backups))
        stem, suffix = path.stem, path.suffix
        if keep == 0:
            path.unlink()
            return
        oldest = path.with_name(f"{stem}.{keep}{suffix}")
        if oldest.exists():
            oldest.unlink()
        for index in range(keep - 1, 0, -1):
            src = path.with_name(f"{stem}.{index}{suffix}")
            dst = path.with_name(f"{stem}.{index + 1}{suffix}")
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.rename(dst)
        first = path.with_name(f"{stem}.1{suffix}")
        if first.exists():
            first.unlink()
        path.rename(first)
        print(f"[журнал] {path.name} достиг {cfg.log.max_mb} МБ, ушёл в {first.name}")
    except Exception as exc:  # ротация не должна ломать работу бота
        print(f"[журнал] не удалось ротировать: {exc}")


def log(*parts):
    line = datetime.now().strftime("%H:%M:%S") + " | " + " ".join(str(p) for p in parts)
    _rotate_log()
    try:
        print(ui.decorate_log(line))
    except Exception:
        try:
            print(line.encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass
    path = _log_file()
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as exc:
        print(f"[журнал] не удалось записать: {exc}")


# =====================================================================
#                            РАБОТА СО СТРАНИЦЕЙ
# =====================================================================
def to_number(text):
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def human_click(locator, timeout=5000, sigma=0.18):
    """Клик в точку по гауссову распределению: чаще центр, но не строго он."""
    box = None
    try:
        locator.scroll_into_view_if_needed(timeout=timeout)
        box = locator.bounding_box()
    except Exception:
        box = None
    if box and box["width"] > 12 and box["height"] > 12:
        x_ratio = min(max(random.gauss(0.5, sigma), 0.12), 0.88)
        y_ratio = min(max(random.gauss(0.5, sigma), 0.12), 0.88)
        locator.click(position={"x": box["width"] * x_ratio, "y": box["height"] * y_ratio},
                      timeout=timeout)
    else:
        locator.click(timeout=timeout)


def retry_pause():
    time.sleep(random.uniform(*RETRY_PAUSE))


def open_page(page, url):
    """Возвращает HTTP-статус или 0, если страница не открылась."""
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        return resp.status if resp else 0
    except Exception as e:
        log("Не удалось открыть", url, "-", str(e)[:100])
        return 0


def goto(page, url):
    return open_page(page, url) != 0


def is_logged_in(page):
    """Вход есть, если на странице стоит isAuth или известен user_id."""
    try:
        return bool(page.evaluate(
            "() => document.body.classList.contains('isAuth') || !!window.user_id"))
    except Exception:
        return False


def persist_session(context, days=30):
    """Делает сессионные cookie постоянными, чтобы вход пережил перезапуск браузера."""
    try:
        cookies = context.cookies()
    except Exception:
        return 0
    expires = time.time() + days * 86400
    saved = 0
    for cookie in cookies:
        try:
            if float(cookie.get("expires") or -1) > 0:
                continue
            item = {
                "name": cookie["name"],
                "value": cookie["value"],
                "domain": cookie["domain"],
                "path": cookie.get("path") or "/",
                "expires": expires,
            }
            if cookie.get("httpOnly"):
                item["httpOnly"] = True
            if cookie.get("secure"):
                item["secure"] = True
            if cookie.get("sameSite"):
                item["sameSite"] = cookie["sameSite"]
            context.add_cookies([item])
            saved += 1
        except Exception:
            continue
    if saved:
        log(f"Сессия закреплена: {saved} cookie")
    return saved


def ensure_login(page):
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    if not is_logged_in(page):
        with ui.busy("Жду входа в аккаунт", "Вход выполнен"):
            print()
            print("  Похоже, вы не вошли в аккаунт. Войдите в окне браузера")
            print("  и нажмите Enter в этой консоли.")
            input()
            open_page(page, HOME_URL)


# =====================================================================
#                          ФАЙЛЫ СОСТОЯНИЯ
# =====================================================================
def read_json(path, default):
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        log("Не удалось прочитать", path.name, "-", str(exc)[:120])
        return default


def atomic_write_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as exc:
        log("Не удалось сохранить", path.name, "-", str(exc)[:120])


# =====================================================================
#                        ПАГИНАЦИЯ СПИСКА КАРТ
# =====================================================================
PAGINATION_JS = r"""
({container, cards}) => {
    const root = document.querySelector(container);
    if (!root) return {current: 1, last: null, hasNext: false, cards: 0};
    const active = root.querySelector('.card-filter-list__pagination-item--active span');
    const text = active ? active.textContent.trim() : '';
    const m = text.match(/(\d+)\s*\/\s*(\d+)/);
    const current = m ? parseInt(m[1], 10) : 1;
    const last = m ? parseInt(m[2], 10) : null;
    const enabled = el => !!el && !el.closest('.card-filter-list__pagination-item--disabled');
    const nextCursor = root.querySelector(
        '.card-filter-list__pagination button[data-cursor-direction="next"]');
    const nextPage = Array.from(
        root.querySelectorAll('.card-filter-list__pagination button[data-page]'))
        .find(b => parseInt(b.getAttribute('data-page'), 10) > current);
    return {
        current: current,
        last: last,
        hasNext: enabled(nextCursor) || enabled(nextPage),
        cards: root.querySelectorAll(cards).length
    };
}
"""

CLICK_NEXT_JS = r"""
({container, cards}) => {
    const root = document.querySelector(container);
    if (!root) return false;
    const active = root.querySelector('.card-filter-list__pagination-item--active span');
    const text = active ? active.textContent.trim() : '';
    const m = text.match(/(\d+)/);
    const current = m ? parseInt(m[1], 10) : 1;
    const enabled = el => !!el && !el.closest('.card-filter-list__pagination-item--disabled');
    const nextCursor = root.querySelector(
        '.card-filter-list__pagination button[data-cursor-direction="next"]');
    if (enabled(nextCursor)) {
        nextCursor.click();
        return true;
    }
    const nextPage = Array.from(
        root.querySelectorAll('.card-filter-list__pagination button[data-page]'))
        .find(b => parseInt(b.getAttribute('data-page'), 10) > current && enabled(b));
    if (enabled(nextPage)) {
        nextPage.click();
        return true;
    }
    return false;
}
"""

CARDS_IDS_JS = r"""
(selector) => Array.from(document.querySelectorAll(selector))
    .map(e => e.getAttribute('data-id'))
"""


def card_ids(page, cards_selector):
    try:
        return page.evaluate(CARDS_IDS_JS, cards_selector)
    except Exception:
        return []


def pagination(page, container, cards):
    try:
        return page.evaluate(PAGINATION_JS, {"container": container, "cards": cards})
    except Exception as exc:
        log("Не удалось прочитать пагинацию:", str(exc)[:120])
        return {"current": 1, "last": None, "hasNext": False, "cards": 0}


def turn_next_page(page, container, cards, timeout=20.0):
    """Жмёт «Вперёд» и ждёт, пока список карт реально сменится."""
    before = card_ids(page, cards)
    try:
        clicked = page.evaluate(CLICK_NEXT_JS, {"container": container, "cards": cards})
    except Exception as exc:
        log("Не удалось переключить страницу:", str(exc)[:120])
        return False
    if not clicked:
        return False

    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.3)
        after = card_ids(page, cards)
        if after and after != before:
            return True
    log("Список карт не сменился после переключения страницы.")
    return False


# =====================================================================
#                     ЗАЩИТА ОТ ДВОЙНОГО ЗАПУСКА
# =====================================================================
def _pid_alive(pid):
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        import ctypes

        process_query_limited_information = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def acquire_single_instance():
    """Возвращает PID уже запущенного бота или 0, если запуск разрешён."""
    if LOCK_FILE.exists():
        try:
            pid = int(LOCK_FILE.read_text(encoding="utf-8").strip() or "0")
        except Exception:
            pid = 0
        if _pid_alive(pid):
            return pid
        log("Нашёл старый lock-файл без живого процесса, перезапускаюсь.")
    try:
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
        atexit.register(release_single_instance)
    except Exception as exc:
        print(f"Не удалось создать {LOCK_FILE.name}: {exc}")
    return 0


def release_single_instance():
    try:
        if LOCK_FILE.exists() and LOCK_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK_FILE.unlink()
    except Exception:
        pass
