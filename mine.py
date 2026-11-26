"""Шахта: долбим кнопку, пока не кончатся удары."""

import random
import re
import time

from common import MINE_URL, human_click, retry_pause
from config import CFG as cfg

MINE_PAUSE = (cfg.mine.pause_min, cfg.mine.pause_max)
MINE_BREAK_CHANCE = cfg.mine.break_chance
MINE_BREAK = (cfg.mine.break_min, cfg.mine.break_max)


def micro_pause():
    # чаще короткие паузы, изредка подлиннее, всегда в пределах MINE_PAUSE
    d = random.lognormvariate(-0.1, 0.35)
    return min(max(d, MINE_PAUSE[0]), MINE_PAUSE[1])


def run_mine(page, interactive=True, should_stop=None):
    print("\nОткрываем шахту...")

    page.goto(MINE_URL, wait_until="domcontentloaded", timeout=60000)

    tap_button = page.locator("button.main-mine__game-tap")
    tap_button.wait_for(state="visible", timeout=60000)

    if interactive:
        input("Проверь профиль и шахту в браузере, затем нажми Enter... ")
    print("Остановить шахту и вернуться в меню: Ctrl+C")

    while True:
        if should_stop and should_stop():
            print("Шахта остановлена.")
            return
        try:
            text = page.locator("body").inner_text(timeout=10000)
            match = re.search(r"Ударов:\s*(\d+)", text)

            if not match:
                print("Счётчик не найден. Повторная проверка...")
                retry_pause()
                continue

            remaining = int(match.group(1))
            print(f"Осталось ударов: {remaining}")

            if remaining == 0:
                print("Шахта завершена!")
                return

            if remaining < 0:
                retry_pause()
                continue

            if not tap_button.is_visible() or not tap_button.is_enabled():
                print("Кнопка шахты недоступна. Повторная попытка...")
                retry_pause()
                continue

            human_click(tap_button)

        except Exception as e:
            print(f"Временная ошибка шахты: {e}")
            retry_pause()
            continue

        time.sleep(micro_pause())

        # изредка короткая «отвлекающая» пауза
        if random.random() < MINE_BREAK_CHANCE:
            wait = random.uniform(*MINE_BREAK)
            print(f"Небольшая пауза {wait:.0f} сек...")
            time.sleep(wait)
