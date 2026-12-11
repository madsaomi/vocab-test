"""Port of src/server/vocabulary-xlsx.ts onto openpyxl.

Same columns, checks and error texts. ``read_vocabulary`` raises
``VocabularyValidationError`` for file-level problems and otherwise returns
``{"rows": [...], "errors": [...]}`` with per-row validation messages.
"""
from io import BytesIO
import re
import unicodedata
import zipfile
from urllib.parse import urlparse

from openpyxl import load_workbook

from .validation import has_unsafe_chars

GENERIC_VOCABULARY_READ_ERROR = (
    "Не удалось прочитать XLSX. Проверьте формат, ограничения файла и отсутствие "
    "макросов или внешних подключений."
)

ARCHIVE_LIMIT_ERROR = (
    "Архив превышает лимит или содержит защищённые, внешние либо активные компоненты."
)

VOCABULARY_HEADERS = [
    "Level", "Unit", "Day", "Word", "Translation", "Part of Speech", "Definition",
    "Example 1", "Example 2", "Alternative Answers", "Image", "Audio", "Word ID", "Sense ID", "CEFR",
]

_MAX_FILE = 2 * 1024 * 1024
_MAX_EXPANDED = 12 * 1024 * 1024
_MAX_ROWS = 1000
_REQUIRED = ["Level", "Unit", "Day", "Word", "Translation", "Word ID", "Sense ID"]
_LIMITS = {
    "Level": 60, "Unit": 120, "Word": 120, "Translation": 250, "Word ID": 120, "Sense ID": 120,
    "Part of Speech": 40, "Definition": 500, "Example 1": 300, "Example 2": 300,
}
_MULTILINE = frozenset({"Definition", "Example 1", "Example 2"})
_ACTIVE_ARCHIVE = re.compile(
    r"(^|/)(vba[^/]*|externalLinks|embeddings|activeX|macrosheets|connections\.xml)(/|$)",
    re.IGNORECASE,
)
_DAY_PATTERN = re.compile(r"^[1-9][0-9]{0,3}$")
_CEFR_PATTERN = re.compile(r"^[ABC][12]$")


class VocabularyValidationError(Exception):
    """A problem with the file or its contents, with a user-facing Russian message."""


def vocabulary_error_message(error: BaseException) -> str:
    if isinstance(error, VocabularyValidationError):
        return str(error)
    return GENERIC_VOCABULARY_READ_ERROR


def _inspect_archive(data: bytes) -> None:
    """Reject oversized or active archives before openpyxl touches them."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        raise VocabularyValidationError(GENERIC_VOCABULARY_READ_ERROR) from None
    with archive:
        infos = archive.infolist()
        if len(infos) > 100:
            raise VocabularyValidationError(ARCHIVE_LIMIT_ERROR)
        expanded = 0
        for info in infos:
            expanded += info.file_size
            if expanded > _MAX_EXPANDED:
                raise VocabularyValidationError(ARCHIVE_LIMIT_ERROR)
            if _ACTIVE_ARCHIVE.search(info.filename):
                raise VocabularyValidationError(ARCHIVE_LIMIT_ERROR)
            if info.flag_bits & 0x1:
                raise VocabularyValidationError(ARCHIVE_LIMIT_ERROR)


def _cell_text(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _cell_kind(cell) -> str:
    """One of the ExcelJS value types: string / number / hyperlink / other."""
    if cell.hyperlink is not None and cell.value is not None:
        return "hyperlink"
    if cell.data_type == "n":
        return "number"
    if cell.data_type in ("s", "str", "inlineStr"):
        return "string"
    # formula ("f"), boolean ("b"), date ("d"), error ("e") and the rest are rejected.
    return "other"


def _is_number_cell(cell) -> bool:
    return cell.data_type == "n"


def _read_cell_value(cell, header: str) -> str:
    if header in ("Image", "Audio") and _cell_kind(cell) == "hyperlink":
        target = cell.hyperlink.target
        text = target.strip() if isinstance(target, str) else ""
        return unicodedata.normalize("NFC", text) if text else ""
    return unicodedata.normalize("NFC", _cell_text(cell).strip())


def _valid_https_url(value: str) -> bool:
    if not value.lower().startswith("https://") or any(ch.isspace() for ch in value):
        return False
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and not parsed.username
        and not parsed.password
    )


def read_vocabulary(data: bytes) -> dict:
    if not data or len(data) > _MAX_FILE:
        raise VocabularyValidationError("Допустим XLSX объёмом до 2 МБ.")
    _inspect_archive(data)

    try:
        workbook = load_workbook(BytesIO(data), data_only=False)
    except Exception:
        raise VocabularyValidationError(GENERIC_VOCABULARY_READ_ERROR) from None

    sheets = workbook.worksheets
    if not sheets or len(sheets) != 1:
        raise VocabularyValidationError("Поместите словарь на один лист.")
    sheet = sheets[0]

    columns = {}
    errors = []
    for cell in sheet[1]:
        if cell.value is None:
            continue
        raw = cell.value
        header = raw.strip() if isinstance(raw, str) else None
        if not header or header not in VOCABULARY_HEADERS or header in columns:
            errors.append(f"Строка 1, столбец {cell.column}: неизвестный или повторяющийся заголовок.")
        else:
            columns[header] = cell.column

    for header in _REQUIRED:
        if header not in columns:
            errors.append(f"Строка 1: отсутствует столбец {header}.")
    if errors:
        return {"rows": [], "errors": errors}

    if sheet.max_row > _MAX_ROWS + 1:
        raise VocabularyValidationError("Файл должен содержать не более 1 000 строк данных.")

    header_positions = set(columns.values())
    rows = []
    senses = {}
    prompts = {}
    set_sizes = {}

    for row in sheet.iter_rows(min_row=2):
        line = row[0].row
        row_errors = []

        for cell in row:
            index = cell.column
            if cell.value is None:
                continue
            if index not in header_positions:
                row_errors.append(f"Столбец {index} без заголовка.")
            elif _cell_kind(cell) not in ("string", "number", "hyperlink"):
                row_errors.append(f"Столбец {index}: допустимы текст и числа. Формулы запрещены.")

        values = {}
        for header, index in columns.items():
            cell = sheet.cell(row=line, column=index)
            if _is_number_cell(cell) and header not in ("Day", "Unit"):
                row_errors.append(f"{header}: введите текст.")
            value = _read_cell_value(cell, header)
            if len(value) > (_LIMITS.get(header, 1000)):
                row_errors.append(f"{header}: значение слишком длинное.")
            if has_unsafe_chars(value, allow_newlines=header in _MULTILINE):
                row_errors.append(f"{header}: уберите управляющие и невидимые символы.")
            if header in _REQUIRED and not value:
                row_errors.append(f"{header}: обязательное поле.")
            values[header] = value

        def get(header: str) -> str:
            return values.get(header, "")

        day_text = get("Day")
        if not _DAY_PATTERN.fullmatch(day_text):
            row_errors.append("Day: укажите целое число от 1 до 9 999.")

        cefr = get("CEFR").upper()
        if cefr and not _CEFR_PATTERN.fullmatch(cefr):
            row_errors.append("CEFR: укажите A1, A2, B1, B2, C1 или C2.")

        for header in ("Image", "Audio"):
            value = get(header)
            if value and not _valid_https_url(value):
                row_errors.append(f"{header}: укажите корректную HTTPS-ссылку.")

        if any(len(variant.strip()) > (_LIMITS.get("Word", 120))
               for variant in get("Alternative Answers").split("|")):
            row_errors.append("Alternative Answers: каждый вариант не длиннее 120 символов.")

        if not row_errors:
            day = int(day_text)
            item = {
                "line": line,
                "level": get("Level"),
                "unit": get("Unit"),
                "day": day,
                "word": get("Word"),
                "translation": get("Translation"),
                "part_of_speech": get("Part of Speech"),
                "definition": get("Definition"),
                "example_1": get("Example 1"),
                "example_2": get("Example 2"),
                "alternative_answers": list(dict.fromkeys(
                    variant.strip()
                    for variant in get("Alternative Answers").split("|")
                    if variant.strip()
                )),
                "image": get("Image"),
                "audio": get("Audio"),
                "word_key": get("Word ID"),
                "sense_key": get("Sense ID"),
            }
            if cefr:
                item["cefr"] = cefr

            identity = (item["word_key"], item["sense_key"])
            prompt = (item["level"], day, item["translation"].lower())
            set_key = (item["level"], day)

            previous_sense = senses.get(identity)
            previous_prompt = prompts.get(prompt)
            if previous_sense:
                row_errors.append(f"Пара Word ID и Sense ID уже указана в строке {previous_sense}.")
            if previous_prompt and not previous_sense:
                row_errors.append(
                    f"Перевод совпадает со строкой {previous_prompt} в том же дне и уровне."
                )
            if set_sizes.get(set_key, 0) >= 100:
                row_errors.append("В одном учебном дне допускается до 100 слов.")
            if not row_errors:
                rows.append(item)
                senses[identity] = line
                prompts[prompt] = line
                set_sizes[set_key] = set_sizes.get(set_key, 0) + 1

        errors.extend(f"Строка {line}: {error}" for error in row_errors)

    if not rows and not errors:
        errors.append("Добавьте хотя бы одну строку словаря.")
    return {"rows": rows, "errors": errors}
