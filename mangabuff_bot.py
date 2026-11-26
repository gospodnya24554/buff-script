"""Mangabuff Bot — точка входа.

Режимы:
  1. Шахта
  2. Карт-бои (добивает заданное число через возврат на главную)
  3. Торговля
  4. Пробуждение карт и снятие пробуждения
  5. Дейлики
  6. Бафы
  7. Квиз
  8. Чтение глав (ищем карту)
  9. Клуб (автовклад и кристаллы)

Конфиг: папка «конфиг» на рабочем столе (config.yaml).
Модули лежат в пакете mangabuff/.
"""

import os

from playwright.sync_api import sync_playwright

import activities, awakening, battles, club, mine, quiz, reader, trading
import config
import ui
from common import (
    HOME_URL,
    acquire_single_instance,
    ensure_login,
    log,
    open_page,
)

CFG = config.CFG
PROJECT_DIR = config.PROJECT_DIR


# =====================================================================
#                           ГЛАВНОЕ МЕНЮ
# =====================================================================
MENU_ITEMS = (
    ("1", "Шахта", "копаем ресурсы"),
    ("2", "Карт-бои", "заданное число боёв"),
    ("3", "Торговля", "авто-сделки"),
    ("4", "Пробуждение карт", "+ автоснятие"),
    ("5", "Дейлики", "забрать награды"),
    ("6", "Бафы", "выбрать / снять"),
    ("7", "Квиз", "пройти вопросы"),
    ("8", "Чтение глав", "ищем карту"),
    ("9", "Клуб", "автовклад и кристаллы"),
    ("0", "Выход", None),
)


def choose_mode():
    ui.menu(MENU_ITEMS, footer="Введи цифру и нажми Enter.")
    valid = {item[0] for item in MENU_ITEMS}
    while True:
        choice = ui.ask("Режим (0-9):").strip()
        if choice in valid:
            return choice
        ui.bad("Такого пункта нет — введи цифру от 0 до 9.")


def ask_quiz_count():
    default = int(CFG.quiz.answers or 0)
    prompt = f"Сколько вопросов пройти? ({default})" if default else "Сколько вопросов пройти?"
    while True:
        raw = ui.ask(prompt).strip()
        if not raw and default:
            return default
        try:
            count = int(raw)
            if count > 0:
                return count
            ui.bad("Введи число больше нуля.")
        except ValueError:
            ui.bad("Нужно ввести целое число.")


def ask_battles_count():
    while True:
        try:
            count = int(ui.ask("Сколько боёв провести?").strip())
            if count > 0:
                return count
            ui.bad("Введи число больше нуля.")
        except ValueError:
            ui.bad("Нужно ввести целое число.")


def run_awakening_menu(page):
    while True:
        limit = awakening.MAX_CARDS or "без лимита"
        mode = {"auto": "авто", "confirm": "с подтверждением",
                "off": "выключено"}.get(awakening.UNAWAKEN_MODE, awakening.UNAWAKEN_MODE)
        queue = len(awakening.load_awaken_queue())
        cycle = "цикл до пустой энергии" if awakening.REPEAT else "один круг"
        ui.menu(
            (
                ("1", "Пробуждение + автоснятие", "крутит, пока есть энергия"),
                ("2", "Только пробуждение", "без снятия"),
                ("3", "Снять очередь", "awakening_failed_cards.json"),
                ("4", "Показать журнал пробуждений", None),
                ("5", "Диагностика страниц", None),
                ("0", "Назад", None),
            ),
            title="Пробуждение карт",
            footer=f"лимит: {limit} · снятие: {mode} · {cycle} · в очереди: {queue}",
        )

        choice = ui.ask("Действие (0-5):").strip()
        if choice == "0":
            return
        if choice == "1":
            awakening.run_awakening(page, do_removal=True)
        elif choice == "2":
            awakening.run_awakening(page, do_removal=False, repeat=False)
        elif choice == "3":
            pending = awakening.load_awaken_queue()
            if not pending:
                log("Очередь пуста — снимать нечего.")
            else:
                awakening.remove_awakenings(page, pending)
        elif choice == "4":
            awakening.show_awakening_journal()
        elif choice == "5":
            awakening.run_awakening_diagnostics(page)
        else:
            continue

        ui.ask("Enter — назад в меню пробуждения").strip()


def run_buff_menu(page):
    while True:
        ui.section("Бафы")
        if not activities.open_battle_home(page):
            ui.bad("Не удалось открыть боевой штаб.")
            return
        print(activities.buffs_text(page))
        choice = ui.ask("Номер бафа (0 — снять, Enter — назад):").strip()
        if not choice:
            return
        if choice == "0":
            ok_result, message = activities.clear_buff(page)
        else:
            ok_result, message = activities.select_buff(page, choice)
        (ui.ok if ok_result else ui.bad)(message)


def run_daily_menu(page):
    ui.section("Дейлики")
    if not activities.open_battle_home(page):
        ui.bad("Не удалось открыть боевой штаб.")
        return
    print(activities.daily_text(page))
    result = activities.run_daily(page)
    print()
    print(activities.daily_summary_text(result))


def run_club_menu(page):
    ui.section("Клуб")
    if not club.open_club(page):
        ui.bad("Клуб не открылся. Проверь, что ты в клубе, или задай club.url.")
        return

    while True:
        state = club.read_state(page)
        print("\n" + club.club_text(state))
        ui.menu(
            (
                ("1", "Включить/выключить автовклад", None),
                ("2", "Задать лимит автовклада", None),
                ("3", "Внести кристаллы", "до дневного лимита"),
                ("4", "Обновить", None),
                ("0", "Назад", None),
            ),
            title="Клуб",
        )
        choice = ui.ask("Действие:").strip()

        if choice == "0":
            return
        if choice == "1":
            enabled = not (state or {}).get("auto", {}).get("enabled", False)
            ok_result, message = club.set_autoboost(page, enabled=enabled)
            (ui.ok if ok_result else ui.bad)(message)
        elif choice == "2":
            raw = ui.ask("Лимит в сутки (1-200):").strip()
            if raw.isdigit():
                ok_result, message = club.set_autoboost(page, enabled=True, limit=int(raw))
                print(("OK: " if ok else "Не вышло: ") + message)
        elif choice == "3":
            ok, message = club.contribute_crystal(page, None)
            print(("OK: " if ok else "Не вышло: ") + message)
        elif choice == "4":
            continue


def run_mode(page, choice):
    try:
        if choice == "1":
            mine.run_mine(page)
        elif choice == "2":
            count = ask_battles_count()
            buff = activities.auto_buff(page)
            if buff:
                log("Авто-баф:", buff[1])
            battles.run_battles(page, count)
            if CFG.battles.claim_dailies:
                claimed = activities.claim_daily(page)
                if claimed:
                    log(f"Дейлики: забрано {len(claimed)}")
        elif choice == "3":
            trading.run_trading(page)
        elif choice == "4":
            run_awakening_menu(page)
        elif choice == "5":
            run_daily_menu(page)
        elif choice == "6":
            run_buff_menu(page)
        elif choice == "7":
            count = ask_quiz_count()
            result = quiz.run_quiz(page, count)
            print("\n" + quiz.quiz_summary_text(result))
        elif choice == "8":
            result = reader.run_reader(page)
            print("\n" + reader.reader_summary_text(result))
        elif choice == "9":
            run_club_menu(page)
    except KeyboardInterrupt:
        ui.warn("Остановлено пользователем, возвращаюсь в меню.")
    except Exception as exc:
        ui.bad(f"Ошибка режима: {repr(exc)[:300]}")


# =====================================================================
#                              ЗАПУСК
# =====================================================================
def show_header():
    ui.clear()
    ui.banner()
    ui.section("Профиль запуска")
    ui.info(f"Конфиг: {CFG['path']}")
    for warning in config.WARNINGS:
        ui.warn(warning)

    if awakening.UNAWAKEN_MODE == "off":
        ui.info("Снятие пробуждения: выключено (awakening.unawaken.mode = off)")
    elif awakening.UNAWAKEN_MODE == "confirm":
        ui.info("Снятие пробуждения: с подтверждением вводом СНЯТЬ")
    else:
        ui.info("Снятие пробуждения: автоматически (только карты текущего запуска)")


def main():
    ui.init()
    ui.splash()
    show_header()

    busy_pid = acquire_single_instance()
    if busy_pid:
        print()
        ui.warn(f"Бот уже запущен в другом окне (PID {busy_pid}).")
        ui.info("Закрой его или удали .bot.lock рядом со скриптом, если процесс не живой.")
        ui.ask("Enter — закрыть").strip()
        return

    profile_dir = PROJECT_DIR / CFG.bot.profile_dir
    browser_proxy = str(CFG.bot.proxy or "").strip()
    with sync_playwright() as p:
        with ui.busy("Запускаю браузер и профиль", "Браузер запущен"):
            context = p.chromium.launch_persistent_context(
                str(profile_dir),
                headless=bool(CFG.bot.headless),
                locale=CFG.bot.locale,
                viewport={"width": int(CFG.bot.viewport_width),
                          "height": int(CFG.bot.viewport_height)},
                proxy={"server": browser_proxy} if browser_proxy else None,
            )
        page = context.pages[0] if context.pages else context.new_page()
        page.on("dialog", lambda d: d.accept())
        for pg in context.pages:
            pg.on("websocket", trading.on_ws)
        context.on("page", lambda pg: pg.on("websocket", trading.on_ws))

        try:
            with ui.busy("Открываю mangabuff.ru", "Страница открыта"):
                open_page(page, HOME_URL)
            with ui.busy("Проверяю вход в аккаунт", "Аккаунт в порядке"):
                ensure_login(page)

            while True:
                choice = choose_mode()
                if choice == "0":
                    ui.ok("Выход. Хорошей охоты!")
                    break
                with ui.enter_to_stop():
                    run_mode(page, choice)
                ui.ask("\nEnter — вернуться в главное меню").strip()
                with ui.busy("Возвращаюсь на главную"):
                    open_page(page, HOME_URL)
        except KeyboardInterrupt:
            print()
            ui.warn("Остановлено пользователем.")
        finally:
            with ui.busy("Закрываю браузер", "Браузер закрыт"):
                try:
                    context.close()
                except Exception:
                    pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
        ui.warn("Остановлено пользователем.")
    except Exception as exc:
        ui.bad(f"Критическая ошибка: {exc}")
