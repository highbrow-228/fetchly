# Local imports
from fetchly.extractors.enums import Result

_BLOCKED_TEXT = (
    "Не вийшло: платформа тимчасово блокує завантаження. Спробуйте пізніше."
)
UNKNOWN_FAILURE_TEXT = "Не вийшло: сталася внутрішня помилка."
# Every failure gets a reply that says why
# results not listed here get UNKNOWN_FAILURE_TEXT
FAILURE_TEXTS = {
    Result.FAILED: (
        "Не вийшло: платформа не віддала цей допис. Можливо, його видалено,"
        " приховано або він ще недоступний — спробуйте надіслати посилання"
        " пізніше."
    ),
    Result.NO_MEDIA: (
        "Не вийшло: у цьому дописі не знайшлося ні фото, ні відео."
    ),
    Result.TIMEOUT: "Не вийшло: завантаження тривало надто довго.",
    Result.LOGIN_REQUIRED: (
        "Не вийшло: цей допис видно лише після входу в акаунт."
    ),
    Result.TOO_LARGE: "Не вийшло: файл завеликий.",
    Result.TOO_LONG: "Не вийшло: відео задовге.",
    Result.BLOCKED: _BLOCKED_TEXT,
    Result.PAUSED: _BLOCKED_TEXT,
}
