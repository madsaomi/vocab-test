"""Shared server-side input validation (the browser attributes are only a convenience).

Every helper raises :class:`InputError` (a ``ValueError``) whose message is a ready-to-show
Russian sentence, so a view can put ``str(exc)`` straight into a form error.
"""
import json
import re
import unicodedata
from datetime import date

# Limits shared by the views and the templates (keep the HTML attributes in sync).
ANSWER_MAX = 250
NAME_MAX = 120
GROUP_TITLE_MAX = 120
LEVEL_MAX = 60
REASON_MAX = 120
NOTE_MAX = 300
SEARCH_MAX = 100
UNIT_MAX = 120
EMAIL_MAX = 150  # Account.username is varchar(150)
PASSWORD_MAX = 128
PHONE_MIN, PHONE_MAX = 7, 20
DATE_MIN = date(2020, 1, 1)
DATE_MAX = date(2100, 12, 31)
INT32_MAX = 2_147_483_647
COUNTER_MAX = 100_000  # question / round_number: far above any real session, far below int32
EVENT_ID_MAX = 120
JSON_MAX_BYTES = 64 * 1024
JSON_MAX_DEPTH = 8
JSON_MAX_INT_DIGITS = 20  # Telegram chat ids reach 16 digits; 4300+ digits is the DoS case

PHONE_RE = re.compile(r"\+?[0-9][0-9 \-]{5,18}[0-9]")
TELEGRAM_CODE_RE = re.compile(r"[0-9A-F]{12}")
_ASCII_INT = re.compile(r"[0-9]{1,10}")
_ASCII_SIGNED_INT = re.compile(r"-?[0-9]{1,10}")
_ASCII_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# Bidi overrides/isolates and marks: they let text render as something other than it is.
_BIDI = frozenset(
    list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A)) + [0x200E, 0x200F, 0x061C]
)


class InputError(ValueError):
    """Invalid user input; ``str(exc)`` is a Russian message fit for the UI."""


def _reason(char: str, allow_newlines: bool) -> bool:
    if ord(char) in _BIDI:
        return True
    category = unicodedata.category(char)
    if category == "Cc":
        return not (allow_newlines and char in "\n\t")
    return category in ("Cs", "Co", "Zl", "Zp")


def clean_text(value, *, max_len, min_len=1, allow_newlines=False, label="Поле"):
    """Strip and validate free text; returns the NFC-normalised string.

    Rejects NUL/control characters (``\\n``/``\\t`` are allowed only with
    ``allow_newlines``), bidi overrides and isolates, line/paragraph separators,
    whitespace-only input and lengths outside ``min_len..max_len`` (code points).
    """
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise InputError(f"{label}: ожидается текст.")
    text = value.strip()
    if allow_newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    if any(_reason(char, allow_newlines) for char in text):
        raise InputError(f"{label}: уберите управляющие и невидимые символы.")
    text = unicodedata.normalize("NFC", text)
    if len(text) < min_len:
        if min_len <= 1:
            raise InputError(f"{label}: введите значение.")
        raise InputError(f"{label}: минимум символов — {min_len}.")
    if len(text) > max_len:
        raise InputError(f"{label}: не больше {max_len} символов.")
    return text


def clean_int(value, *, min, max, label="Число"):  # noqa: A002 - mirrors the spec'd signature
    """Parse an integer written with ASCII digits only (no spaces, ``+``, ``_`` or ``٣``)."""
    if isinstance(value, bool):
        raise InputError(f"{label}: введите целое число.")
    if isinstance(value, int):
        parsed = value
    else:
        pattern = _ASCII_SIGNED_INT if min < 0 else _ASCII_INT
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise InputError(f"{label}: введите целое число от {min} до {max}.")
        parsed = int(value)
    if not min <= parsed <= max:
        raise InputError(f"{label}: введите целое число от {min} до {max}.")
    return parsed


def clean_date(value, *, min=DATE_MIN, max=DATE_MAX, label="Дата"):  # noqa: A002
    """Parse ``YYYY-MM-DD`` (ASCII) inside ``min..max`` and return a ``date``."""
    if not isinstance(value, str) or not _ASCII_DATE.fullmatch(value):
        raise InputError(f"{label}: укажите дату в формате ГГГГ-ММ-ДД.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise InputError(f"{label}: такой даты не существует.") from None
    if not min <= parsed <= max:
        raise InputError(
            f"{label}: допустимы даты с {min.strftime('%d.%m.%Y')} по {max.strftime('%d.%m.%Y')}."
        )
    return parsed


def clean_answer(value):
    """A student's written answer: 1..250 characters, not whitespace-only."""
    return clean_text(value, max_len=ANSWER_MAX, label="Ответ")


def clean_phone(value, *, label="Телефон"):
    """Optional phone: digits, spaces, hyphens and a leading ``+``; 7..20 characters."""
    text = clean_text(value, max_len=PHONE_MAX, min_len=PHONE_MIN, label=label)
    if not PHONE_RE.fullmatch(text):
        raise InputError(f"{label}: только цифры, пробелы, дефисы и «+», от {PHONE_MIN} до {PHONE_MAX} символов.")
    return text


def int_in_range(value, low, high):
    """True for a JSON number (int, or an integral float) within ``low..high``."""
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        if not value.is_integer():  # also False for inf and nan
            return False
        value = int(value)
    return isinstance(value, int) and low <= value <= high


def _reject_constant(name):
    raise ValueError(f"Invalid JSON constant: {name}")


def _parse_int(text):
    if len(text.lstrip("-")) > JSON_MAX_INT_DIGITS:
        raise ValueError("Integer is too large")
    return int(text)


def _depth_exceeded(text, limit):
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                return True
        elif char in "]}":
            depth -= 1
    return False


def load_json(raw, *, max_bytes=JSON_MAX_BYTES, max_depth=JSON_MAX_DEPTH, allow_empty=False):
    """Decode a JSON request body with a size cap, a nesting cap and bounded integers.

    Raises :class:`InputError` for anything unparseable; it never raises
    ``RecursionError``/``ValueError`` from the parser.
    """
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if len(raw) > max_bytes:
        raise InputError("Запрос слишком большой.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("Некорректный JSON.") from None
    if not text.strip():
        if allow_empty:
            return {}
        raise InputError("Пустой запрос.")
    if _depth_exceeded(text, max_depth):
        raise InputError("Слишком глубокая вложенность JSON.")
    try:
        return json.loads(text, parse_constant=_reject_constant, parse_int=_parse_int)
    except (ValueError, RecursionError):
        raise InputError("Некорректный JSON.") from None


_NAME_EXTRA = frozenset(" -'’.")


def clean_person_name(value, *, max_len=80, label="Имя"):
    """A person's name: Unicode letters, combining marks, spaces, hyphens, apostrophes, dots."""
    text = clean_text(value, max_len=max_len, label=label)
    for char in text:
        if char not in _NAME_EXTRA and unicodedata.category(char)[0] not in ("L", "M"):
            raise InputError(f"{label}: допустимы только буквы, пробел, дефис, апостроф и точка.")
    if not any(unicodedata.category(char)[0] == "L" for char in text):
        raise InputError(f"{label}: добавьте хотя бы одну букву.")
    return " ".join(text.split())


def has_unsafe_chars(text, *, allow_newlines=False):
    """True if ``text`` holds NUL/control, bidi override or line-separator characters."""
    return any(_reason(char, allow_newlines) for char in text)
