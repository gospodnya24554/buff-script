"""Дашборд-интерфейс консоли на базе Rich (с фоллбэком на ANSI).

Сохраняет совместимость со всеми вызовами в mangabuff_bot.py и common.py:
init, clear, rule, banner, splash, ok, bad, warn, info, section, menu,
ask, busy, intercept, decorate_log, paint.
"""

import contextlib
import ctypes
import io
import os
import sys
import _thread
import threading
import time

try:
    from rich.align import Align
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich import box

    HAS_RICH = True
except Exception:
    HAS_RICH = False

ENABLED = True

R = "\x1b[0m"
B = "\x1b[1m"
DIM = "\x1b[2m"

RED = "\x1b[91m"
GREEN = "\x1b[92m"
YELLOW = "\x1b[93m"
BLUE = "\x1b[94m"
MAGENTA = "\x1b[95m"
CYAN = "\x1b[96m"
WHITE = "\x1b[97m"
GRAY = "\x1b[90m"

LOGO = (
    "  ███╗   ███╗ █████╗ ███╗   ██╗ ██████╗  █████╗ ██████╗ ██╗   ██╗███████╗███████╗",
    "  ████╗ ████║██╔══██╗████╗  ██║██╔════╝ ██╔══██╗██╔══██╗██║   ██║██╔════╝██╔════╝",
    "  ██╔████╔██║███████║██╔██╗ ██║██║  ███╗███████║██████╔╝██║   ██║█████╗  █████╗  ",
    "  ██║╚██╔╝██║██╔══██║██║╚██╗██║██║   ██║██╔══██║██╔══██╗██║   ██║██╔══╝  ██╔══╝  ",
    "  ██║ ╚═╝ ██║██║  ██║██║ ╚████║╚██████╔╝██║  ██║██████╔╝╚██████╔╝██║     ██║     ",
    "  ╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝ ╚═════╝ ╚═╝  ╚═╝╚═════╝  ╚═════╝ ╚═╝     ╚═╝     ",
)

SUBTITLE = "шахта · карт-бои · торговля · пробуждение · дейлики · квиз · клуб"
BOX_W = 68

_console = Console(highlight=False) if HAS_RICH else None


def _win():
    try:
        return ctypes.windll.kernel32
    except Exception:
        return None


def init():
    """Включает ANSI, UTF-8, заголовок и размер окна."""
    global ENABLED, _console
    if os.environ.get("MANGABUFF_FORCE") == "1":
        ENABLED = True
    elif os.environ.get("MANGABUFF_PLAIN") == "1" or not sys.stdout.isatty():
        ENABLED = False

    try:
        import colorama

        colorama.just_fix_windows_console()
    except Exception:
        pass

    k32 = _win()
    if k32 is not None:
        try:
            k32.SetConsoleOutputCP(65001)
            k32.SetConsoleCP(65001)
        except Exception:
            pass

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if ENABLED:
        try:
            os.system("title MANGABUFF BOT  ·  дашборд управления")
            os.system("mode con: cols=112 lines=42")
        except Exception:
            pass

    if HAS_RICH:
        _console = Console(highlight=False, no_color=not ENABLED)


def _w(code):
    return code if ENABLED else ""


def paint(text, color):
    return f"{_w(color)}{text}{R}" if ENABLED else str(text)


def clear():
    if ENABLED:
        if os.name == "nt":
            os.system("cls")
        elif HAS_RICH and _console is not None:
            _console.clear()
        else:
            sys.stdout.write("\x1b[3J\x1b[2J\x1b[H")
            sys.stdout.flush()


def rule(char="─", color=BLUE, width=None):
    if HAS_RICH and _console is not None and ENABLED:
        _console.rule(style="bright_blue")
    else:
        width = width or min(78, _term_width())
        print(paint(char * width, color))


def _term_width(default=80):
    try:
        return max(40, os.get_terminal_size().columns - 2)
    except Exception:
        return default


def banner(version="1.0"):
    if HAS_RICH and _console is not None and ENABLED:
        logo_text = Text()
        colors = ("bright_cyan", "cyan", "bright_blue", "magenta", "bright_magenta", "cyan")
        for i, line in enumerate(LOGO):
            logo_text.append(line + "\n", style=f"bold {colors[i % len(colors)]}")
        logo_text.append(f"\n  {SUBTITLE}", style="dim white")
        panel = Panel(
            Align.center(logo_text),
            title=f"[bold bright_cyan]MANGABUFF BOT[/] [dim]v{version}[/]",
            subtitle="[dim]Playwright Automation Dashboard[/]",
            border_style="bright_cyan",
            box=box.ROUNDED,
            padding=(1, 2),
        )
        _console.print(panel)
    else:
        for line in LOGO:
            print(paint(line, CYAN))
        print(f"  {SUBTITLE}  (v{version})\n")


def splash(delay=1.8):
    clear()
    banner()
    if not ENABLED:
        return
    if _console is not None:
        _console.print(Align.center("[dim]Нажмите любую клавишу для продолжения...[/]"))
    start = time.time()
    while time.time() - start < delay:
        if _key_pressed():
            break
        time.sleep(0.05)


def _key_pressed():
    try:
        import msvcrt

        if msvcrt.kbhit():
            msvcrt.getch()
            return True
    except Exception:
        pass
    return False


def ok(text):
    if HAS_RICH and _console is not None and ENABLED:
        _console.print(f"[bold green]  [OK][/] {text}")
    else:
        print(f"  {paint('[OK]', GREEN)} {text}")


def bad(text):
    if HAS_RICH and _console is not None and ENABLED:
        _console.print(f"[bold red]  [ERR][/] {text}")
    else:
        print(f"  {paint('[ERR]', RED)} {text}")


def warn(text):
    if HAS_RICH and _console is not None and ENABLED:
        _console.print(f"[bold yellow]  [WARN][/] {text}")
    else:
        print(f"  {paint('[WARN]', YELLOW)} {text}")


def info(text):
    if HAS_RICH and _console is not None and ENABLED:
        _console.print(f"[bold cyan]  [INFO][/] {text}")
    else:
        print(f"  {paint('[INFO]', CYAN)} {text}")


def section(title, extra=""):
    if HAS_RICH and _console is not None and ENABLED:
        label = f"[bold bright_cyan]{title}[/]"
        if extra:
            label += f" [dim]· {extra}[/]"
        _console.print()
        _console.rule(label, style="cyan", align="left")
    else:
        suffix = f" · {extra}" if extra else ""
        print(f"\n  {paint(title + suffix, CYAN)}")
        rule()


def menu(items, footer=None, title="Главное меню"):
    if HAS_RICH and _console is not None and ENABLED:
        table = Table(
            show_header=True,
            header_style="bold bright_cyan",
            box=box.SIMPLE_HEAVY,
            expand=True,
            border_style="bright_blue",
        )
        table.add_column("#", style="bold yellow", width=5, justify="right")
        table.add_column("Режим", style="bold white")
        table.add_column("Описание", style="dim white")

        for item in items:
            if isinstance(item, (tuple, list)):
                if len(item) >= 3:
                    key, name, desc = item[0], item[1], item[2]
                elif len(item) == 2:
                    key, name, desc = item[0], item[1], ""
                else:
                    key, name, desc = "", str(item[0]), ""
            else:
                key, name, desc = "", str(item), ""
            table.add_row(str(key), str(name), str(desc))

        panel = Panel(
            table,
            title=f"[bold bright_white]{title}[/]",
            subtitle=f"[dim]{footer}[/]" if footer else None,
            border_style="bright_blue",
            box=box.ROUNDED,
            padding=(0, 1),
        )
        _console.print(panel)
    else:
        print(f"\n  === {title} ===")
        for item in items:
            print("  ", item)
        if footer:
            print(f"  {footer}")


def ask(prompt, color=CYAN):
    if HAS_RICH and _console is not None and ENABLED:
        return _console.input(f"[bold bright_cyan]  > {prompt}[/] ")
    return input(f"  {paint('> ' + prompt, color)} ")


@contextlib.contextmanager
def busy(text, ok_text=None):
    if HAS_RICH and _console is not None and ENABLED:
        with _console.status(f"[bold cyan]{text}[/]", spinner="dots"):
            yield
        if ok_text:
            ok(ok_text)
    else:
        info(text)
        yield
        if ok_text:
            ok(ok_text)


@contextlib.contextmanager
def intercept(stop=None, running=None, stdout_only=False):
    """Перехватывает stdout/stderr и оформляет строки через decorate_log."""
    orig_out = sys.stdout
    orig_err = sys.stderr

    class _Stream(io.TextIOBase):
        def __init__(self, target):
            self._target = target
            self._buf = ""

        def write(self, s):
            if not s:
                return 0
            self._buf += s
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                self._target.write(decorate_log(line) + "\n")
            return len(s)

        def flush(self):
            if self._buf:
                self._target.write(decorate_log(self._buf))
                self._buf = ""
            self._target.flush()

    sys.stdout = _Stream(orig_out)
    if not stdout_only:
        sys.stderr = _Stream(orig_err)
    try:
        yield
    finally:
        sys.stdout.flush()
        if not stdout_only:
            sys.stderr.flush()
        sys.stdout = orig_out
        sys.stderr = orig_err


def decorate_log(line):
    if not ENABLED:
        return line
    low = line.lower()
    if "[err]" in low or "ошибка" in low or "error" in low or "traceback" in low:
        return paint(line, RED)
    if "[warn]" in low or "предупрежден" in low:
        return paint(line, YELLOW)
    if "[ok]" in low or "успешно" in low or "готово" in low:
        return paint(line, GREEN)
    if "[info]" in low:
        return paint(line, CYAN)
    return line


@contextlib.contextmanager
def enter_to_stop():
    """В фоне слушает Enter (на Windows) и мягко прерывает режим без краша Chromium."""
    stop_evt = threading.Event()

    def _watcher():
        try:
            import msvcrt
        except Exception:
            return
        while not stop_evt.is_set():
            try:
                if msvcrt.kbhit():
                    ch = msvcrt.getch()
                    if ch in (b"\r", b"\n"):
                        _thread.interrupt_main()
                        return
            except Exception:
                return
            time.sleep(0.08)

    t = threading.Thread(target=_watcher, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop_evt.set()
