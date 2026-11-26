"""Конфиг бота: читается из папки «конфиг» на рабочем столе.

Файл: <Рабочий стол>/конфиг/config.yaml
Путь можно переопределить переменной окружения MANGABUFF_CONFIG
или ключом --config при запуске.
Запуск с --no-config берёт встроенные значения и вообще не трогает файл.

Если файла нет — он создаётся с настройками по умолчанию.
Недостающие ключи берутся из DEFAULT_YAML, так что старый конфиг
не сломается после обновления скрипта.
"""

import os
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULT_YAML = r"""# ============================================================
#  Mangabuff Bot — конфиг
#  Меняй значения и перезапускай бота. Файл читается при старте.
#  Если удалить ключ — подставится значение по умолчанию.
# ============================================================

bot:
  profile_dir: "mangabuff_profile"   # папка с профилем Chromium (рядом со скриптом)
  proxy: ""                          # socks5://127.0.0.1:10808 для браузера (пусто = напрямую)
  headless: false                    # true = без окна браузера
  locale: "ru-RU"
  viewport_width: 1280
  viewport_height: 800

log:
  file: "bot_log.txt"                # журнал рядом со скриптом
  max_mb: 2                          # при таком размере журнал уходит в архив
  backups: 5                         # сколько архивных копий хранить

mine:
  pause_min: 0.6                     # пауза между ударами, сек
  pause_max: 1.8
  break_chance: 0.03                 # шанс «отвлечься» после удара
  break_min: 4                       # длина такой паузы, сек
  break_max: 15

battles:
  max_retries: 5                     # попыток на одно действие в бою
  retry_pause_min: 0.8
  retry_pause_max: 1.6
  step_pause_min: 0.3                # пауза перед нажатием кнопок, сек
  step_pause_max: 1.0
  return_wait_min: 3.0               # пауза после возврата в штаб, сек
  return_wait_max: 4.5
  retry_rounds: 5                    # сколько кругов «на главную и добрать» делать
  max_rounds: 30                     # жёсткий лимит кругов на один запуск
  round_pause_min: 20                # пауза перед новым кругом, сек
  round_pause_max: 60
  auto_buff: ""                      # id бафа (1-8) или часть названия; пусто = не выбирать
  claim_dailies: true                # забирать выполненные дейлики после боёв

cup:
  max_fights: 6                      # максимум боёв в кубке за один заход
  pause_min: 6                       # пауза между боями, сек
  pause_max: 15
  search_timeout: 120                # сколько ждать соперника, сек

club:
  url: ""                            # пусто = определить по профилю
  autoboost: true                    # включать автовклад карт при запуске режима
  autoboost_limit: 10                # лимит автовкладов в сутки
  crystals_per_run: 0                # 0 = сливать все кристаллы, пока не упрётся в лимит

daily:
  enabled: false                     # автозапуск плана по расписанию (по умолчанию только вручную)
  time: "00:10"                      # во сколько запускать, если enabled
  parts: ["mine", "dailies", "quiz", "crystals", "calendar", "ads", "comments"]
  quiz: 10                           # сколько вопросов квиза в плане
  comments_limit: 13                 # дневной лимит комментариев

auto:
  enabled: false                     # мастер-выключатель любых автозапусков
  delay_start: 180                   # пауза после запуска бота перед автозадачами, сек
  pause_between: 120                 # пауза между автозадачами разных пользователей, сек

quiz:
  answers: 0                         # сколько ответов по умолчанию (0 = спрашивать)
  pause_seconds: 3.5                 # пауза после клика (сайт не любит частые)
  wait_next: 25                      # сколько ждать следующий вопрос, сек

reading:
  min_chapters: 100                  # искать манги, где не меньше глав
  max_rating: 7.5                    # и рейтинг не выше
  max_chapters: 200                  # предохранитель на один запуск
  wait_seconds: 11                   # «читать» главу столько секунд (нужно >= 10)
  stop_on_card: true                 # останавливаться на первом дропе
  repeat_hours: 4                    # авточтение: пауза между заходами (карты падают раз в 4 часа)
  cards_per_day: 6                   # авточтение: сколько карт в сутки

trading:
  dry_run: false                     # true = репетиция: ничего не покупает и не постит
  buying_enabled: true
  max_active: 10                     # максимум активных лотов
  fill_to: 0                         # 0 = только правило «5 продаж -> до 5 покупок»
  sales_per_cycle: 5
  buys_per_cycle: 5
  start_credit: 0                    # стартовый счётчик продаж (первый запуск)
  max_pages: 10                      # страниц списка карт на ранг
  max_cards_per_pass: 150            # карт просматривать за проход
  sync_interval_min: 180             # как часто проверять свои лоты, сек
  sync_interval_max: 480
  rescan_pause_min: 300              # пауза, если подходящих лотов нет
  rescan_pause_max: 600
  dry_pause_min: 60                  # пауза между кругами в репетиции
  dry_pause_max: 120
  comments_enabled: true             # постить лоты в /auctions
  first_post_delay_min: 15           # когда уйдёт первый пост, сек
  first_post_delay_max: 21
  comment_min: 50                    # минимальная пауза между постами, сек
  comment_max: 300
  type_delay_min: 25                 # задержка набора, мс
  type_delay_max: 60
  recent_phrases: 30                 # сколько последних фраз не повторять
  publish_other: true                # постить лоты с нестандартной ценой
  stats_every_sync: true             # показывать итоги после проверки лотов
  strategies:
    X:                               # ищем X, платим до 35 C, продаём за 8 S
      search_ranks: ["x"]
      pay_rank: "C"
      max_price: 35
      sell_rank: "S"
      sell_value: 8
    INV:                             # ищем L/V/H/N, платим до 1 S, продаём за 10 C
      search_ranks: ["l", "v", "h", "n"]
      pay_rank: "S"
      max_price: 1
      sell_rank: "C"
      sell_value: 10
  legacy_prices:                     # цены старых лотов -> раздел
    "20D": "INV"

telegram:
  token: ""                          # токен бота от @BotFather
  proxy: ""                          # http:// или socks5:// прокси, если Telegram заблокирован
  allowed_user_ids: []               # [] = любой; иначе только эти Telegram ID
  owner_id: 0                        # Telegram ID владельца (0 = первый, кто напишет /start)
  max_users: 5                       # максимум зарегистрированных пользователей
  idle_close: 600                    # закрывать профиль, если не трогали столько секунд
  poll_timeout: 25                   # long polling, сек
  forward_log: true                  # пересылать строки журнала в чат
  log_file: "bot_log_tg.txt"         # отдельный журнал для ТГ-версии
  headless: false                    # показывать окно браузера
  notify: true                       # присылать события: итоги, дейлики, кубок, ошибки
  check_every: 900                   # как часто проверять дейлики/кубок, сек (0 = выкл)

awakening:
  max_cards: 0                       # всего карт за запуск (0 = без лимита)
  repeat: true                       # цикл «пробуждение -> снятие» до пустой энергии
  max_rounds: 0                      # 0 = без ограничения кругов
  min_atk: 198                       # карта годная, если ATK >= 198 ...
  min_hp: 1800                       # ... или HP >= 1800
  pause_min: 1.2                     # пауза между пробуждениями, сек
  pause_max: 3.0
  reload_every: 25                   # перезагружать страницу каждые N карт (0 = никогда)
  skip_in_trade: true                # не пробуждать карты, выставленные на обмен
  max_pages: 20                      # максимум страниц списка карт
  unawaken:
    enabled: true
    mode: "auto"                     # auto = снимать сразу | confirm = ждать ввода СНЯТЬ | off
    max_per_run: 0                   # 0 = без лимита
    batch_size: 50                   # сколько карт снимать одним запросом
    pause_min: 2.0                   # пауза между батчами, сек
    pause_max: 4.5
    require_match: true              # ATK/HP на странице должны совпасть с логом
"""


class AttrDict(dict):
    """Словарь с доступом через точку: cfg.trading.max_active."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name, value):
        self[name] = value


def _wrap(value):
    if isinstance(value, dict):
        return AttrDict({k: _wrap(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_wrap(v) for v in value]
    return value


def _deep_merge(base, extra):
    result = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def config_dir() -> Path:
    """Папка «конфиг»: сначала рядом с проектом на рабочем столе, потом внутри проекта."""
    env = os.environ.get("MANGABUFF_CONFIG")
    if env:
        return Path(env).expanduser().resolve().parent
    candidates = [PROJECT_DIR.parent / "конфиг", PROJECT_DIR / "конфиг"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return PROJECT_DIR


def config_path() -> Path:
    env = os.environ.get("MANGABUFF_CONFIG")
    if env:
        return Path(env).expanduser().resolve()
    return config_dir() / "config.yaml"


def _validate(cfg):
    """Мелкие правки и предупреждения, чтобы бот не падал от опечатки."""
    warnings = []

    def pair(section, lo, hi):
        a, b = section[lo], section[hi]
        if a > b:
            section[lo], section[hi] = b, a
            warnings.append(f"{lo} > {hi}, поменял местами")

    for section, lo, hi in (
        (cfg.mine, "pause_min", "pause_max"),
        (cfg.mine, "break_min", "break_max"),
        (cfg.battles, "retry_pause_min", "retry_pause_max"),
        (cfg.battles, "step_pause_min", "step_pause_max"),
        (cfg.battles, "return_wait_min", "return_wait_max"),
        (cfg.battles, "round_pause_min", "round_pause_max"),
        (cfg.trading, "sync_interval_min", "sync_interval_max"),
        (cfg.trading, "rescan_pause_min", "rescan_pause_max"),
        (cfg.trading, "dry_pause_min", "dry_pause_max"),
        (cfg.trading, "first_post_delay_min", "first_post_delay_max"),
        (cfg.trading, "type_delay_min", "type_delay_max"),
        (cfg.awakening, "pause_min", "pause_max"),
        (cfg.awakening.unawaken, "pause_min", "pause_max"),
    ):
        pair(section, lo, hi)

    if cfg.trading.comment_min > cfg.trading.comment_max:
        cfg.trading.comment_min, cfg.trading.comment_max = (
            cfg.trading.comment_max, cfg.trading.comment_min)
        warnings.append("comment_min > comment_max, поменял местами")

    mode = str(cfg.awakening.unawaken.mode or "auto").lower()
    if mode not in ("auto", "confirm", "off"):
        warnings.append(f"unawaken.mode = {mode!r} неизвестен, ставлю 'auto'")
        mode = "auto"
    cfg.awakening.unawaken.mode = mode

    for name, strategy in list(cfg.trading.strategies.items()):
        for key in ("search_ranks", "pay_rank", "max_price", "sell_rank", "sell_value"):
            if key not in strategy:
                raise ValueError(f"strategies.{name}: нет ключа {key}")
        if not isinstance(strategy.search_ranks, list) or not strategy.search_ranks:
            raise ValueError(f"strategies.{name}.search_ranks: нужен непустой список")

    return warnings


def load_config(path=None):
    """Возвращает (config, warnings). Создаёт файл, если его нет."""
    if yaml is None:
        raise RuntimeError("Нужен PyYAML: pip install pyyaml")

    path = Path(path) if path else config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    defaults = yaml.safe_load(DEFAULT_YAML) or {}
    if not path.exists():
        try:
            path.write_text(DEFAULT_YAML, encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"Не могу создать конфиг {path}: {exc}") from exc

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError(f"Ошибка в YAML {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise RuntimeError(f"Конфиг {path} должен быть словарём")

    merged = _deep_merge(defaults, raw)
    cfg = _wrap(merged)
    cfg["path"] = str(path)
    cfg["_warnings"] = _validate(cfg)
    return cfg, cfg["_warnings"]


def load_defaults():
    """Только встроенные настройки: файл конфига не читается и не создаётся."""
    if yaml is None:
        raise RuntimeError("Нужен PyYAML: pip install pyyaml")
    cfg = _wrap(yaml.safe_load(DEFAULT_YAML) or {})
    cfg["path"] = "(встроенные настройки, без конфига)"
    cfg["_warnings"] = _validate(cfg)
    return cfg, cfg["_warnings"]


if "--no-config" in sys.argv:
    CFG, WARNINGS = load_defaults()
else:
    CFG, WARNINGS = load_config()
