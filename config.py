"""Настройки из переменных окружения (на Railway — вкладка Variables)."""

import os

from dotenv import load_dotenv

load_dotenv()


def _list(name: str, default: str = "") -> list[str]:
    """Значение вида 'a;b;c' -> ['a', 'b', 'c']."""
    return [x.strip() for x in os.getenv(name, default).split(";") if x.strip()]


BOT_TOKEN = os.getenv("BOT_TOKEN", "")

# Telegram ID владельцев бота (через ; или ,). Необязательно: без него владельцем
# становится единственный подписчик или тот, кто отправит /claim-код из логов.
OWNER_IDS = [int(x) for x in os.getenv("OWNER_ID", "").replace(",", ";").split(";") if x.strip().isdigit()]

# Профессии по умолчанию для нового подписчика; дальше он меняет их в /settings
DEFAULT_TERMS = _list(
    "SEARCH_TERMS",
    "Fachinformatiker Systemintegration;"
    "Fachinformatiker Anwendungsentwicklung;"
    "Kaufmann für Digitalisierungsmanagement",
)

CHECK_INTERVAL_HOURS = float(os.getenv("CHECK_INTERVAL_HOURS", "6"))
MAX_PAGES = int(os.getenv("MAX_PAGES", "20"))            # страниц по 100 на одну профессию
ENRICH_BATCH = int(os.getenv("ENRICH_BATCH", "300"))     # описаний вакансий за один заход
ENRICH_INTERVAL_MIN = float(os.getenv("ENRICH_INTERVAL_MIN", "10"))

# Описание вакансии не загрузилось: повторы с паузами (минуты), потом «проверить вручную»
FETCH_RETRY_MIN = [int(x) for x in _list("FETCH_RETRY_MIN", "10;30;120")]
FETCH_MAX_ATTEMPTS = len(FETCH_RETRY_MIN) + 1
EMPTY_MAX_ATTEMPTS = 2        # ответ без текста описания: ещё одна попытка через сутки
EMPTY_RETRY_HOURS = 24
REFRESH_DAYS = int(os.getenv("REFRESH_DAYS", "14"))   # перечитывать описания известных вакансий
REPARSE_BATCH = 300           # локальный переразбор старых описаний за один заход
NOTIFY_MAX_AGE_DAYS = 7       # не присылать в уведомлениях вакансии старше недели

# Вакансия считается активной, если API отдавал её за последние две проверки
ACTIVE_WINDOW_HOURS = CHECK_INTERVAL_HOURS * 2 + 1

# На Railway база лежит на подключённом Volume и переживает деплои
DB_PATH = os.getenv("DB_PATH") or os.path.join(
    os.getenv("RAILWAY_VOLUME_MOUNT_PATH", ""), "jobs.db"
)
