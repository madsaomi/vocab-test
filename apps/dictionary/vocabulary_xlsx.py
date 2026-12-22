"""Validate legacy imports and three-language Stanford v2 workbooks.

``read_vocabulary`` raises
``VocabularyValidationError`` for file-level problems and otherwise returns
``{"rows": [...], "errors": [...]}`` with per-row validation messages.
"""
from io import BytesIO
from pathlib import Path
import re
import unicodedata
import zipfile
from urllib.parse import urlparse

from openpyxl import load_workbook

from apps.core.validation import has_unsafe_chars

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
TEMPLATE = Path(__file__).with_name("Stanford_Dictionary_v2.0.xlsx")
LANGUAGES = ("RU", "UZ", "KAA")
# Lessons run in Russian and Karakalpak; Uzbek stays optional until it is taught.
V2_REQUIRED = ["Level", "Unit", "Day", "Word", "Translation RU", "Translation KAA", "Part of Speech"]
V2_DETAILS = ["IPA", "Forms", "Synonyms", "Antonyms", "Collocations"]
V2_HEADERS = ["Level", "Unit", "Day", "Word", *(f"Translation {lang}" for lang in LANGUAGES), "Part of Speech"] + [
    "Type", "Definition", "Example 1", "Example 2",
    *(f"Alternative Answers {lang}" for lang in ("EN", *LANGUAGES)),
    "CEFR", *V2_DETAILS, "Image", "Audio", "Word ID", "Sense ID", "Version",
]
V2_CHOICES = {
    "Level": ("Beginner", "Elementary", "Pre-Intermediate", "Intermediate", "Upper-Intermediate",
              "Advanced", "Proficiency", "German A1"),
    "Part of Speech": ("noun", "verb", "adjective", "adverb", "pronoun", "preposition",
                       "conjunction", "determiner", "interjection", "numeral", "phrase"),
    "Type": ("word", "phrase", "phrasal verb", "idiom", "collocation", "abbreviation"),
}
_LIMITS = {
    "Level": 60, "Unit": 120, "Word": 120, "Translation": 250, "Word ID": 120, "Sense ID": 120,
    "Part of Speech": 40, "Definition": 500, "Example 1": 300, "Example 2": 300,
    **{f"Translation {lang}": 250 for lang in LANGUAGES},
    **{field: 500 for field in V2_DETAILS},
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


def _variants(value):
    return list(dict.fromkeys(part.strip() for part in value.split("|") if part.strip()))


def _prompt_key(value, lang):
    if lang == "KAA":
        value = value.replace("I", "ı").replace("İ", "i")
    value = value.translate(str.maketrans("’‘ʻʼ", "''''"))
    return " ".join(value.casefold().split())


def v2_publication_errors(values):
    errors = [f"{header}: обязательное поле." for header in V2_REQUIRED if not values.get(header)]
    for header, options in V2_CHOICES.items():
        if values.get(header) and values[header] not in options:
            errors.append(f"{header}: выберите значение из справочника.")
    return errors


def _validate_v2(values, errors):
    # The export can contain unchanged Russian-only v1 records. Check those
    # against the database before requiring the additional v2 fields.
    if not values.get("Version"):
        errors.extend(v2_publication_errors(values))
    for lang in LANGUAGES:
        if any(len(v) > 250 for v in _variants(values.get(f"Alternative Answers {lang}", ""))):
            errors.append(f"Alternative Answers {lang}: каждый вариант не длиннее 250 символов.")
    word, sense, version = (values.get(k) for k in ("Word ID", "Sense ID", "Version"))
    if sense and not word:
        errors.append("Укажите Word ID из выгрузки.")
    if version and (not word or not sense or not re.fullmatch(r"[1-9][0-9]{0,9}", version)):
        errors.append("Version: нужны оба ID и положительный целый номер версии.")
    if word and sense and not version:
        errors.append("Для изменения слова сохраните Version из выгрузки.")


def read_vocabulary(data: bytes) -> dict:
    if not data or len(data) > _MAX_FILE:
        raise VocabularyValidationError("Допустим XLSX объёмом до 2 МБ.")
    _inspect_archive(data)

    try:
        workbook = load_workbook(BytesIO(data), data_only=False)
    except Exception:
        raise VocabularyValidationError(GENERIC_VOCABULARY_READ_ERROR) from None

    sheets = workbook.worksheets
    v2 = len(sheets) == 3 and set(workbook.sheetnames) == {"Словарь", "Инструкция", "Справочники"}
    if v2:
        if workbook["Инструкция"]["A1"].value != "Stanford Dictionary v2.0":
            raise VocabularyValidationError("Неизвестная версия. Скачайте шаблон Stanford Dictionary v2.0.")
        for name in ("Инструкция", "Справочники"):
            helper = workbook[name]
            if helper.max_row > 1001 or helper.max_column > 64:
                raise VocabularyValidationError("Превышен размер вспомогательного листа.")
            if any(c.data_type == "f" for row in helper for c in row):
                raise VocabularyValidationError(f"Лист «{name}»: формулы запрещены.")
    elif len(sheets) != 1 or len(workbook.sheetnames) != 1:
        raise VocabularyValidationError(
            "Для v1 нужен один лист. Для v2 сохраните листы «Словарь», «Инструкция» и «Справочники»."
        )
    sheet = workbook["Словарь"] if v2 else sheets[0]
    required = V2_REQUIRED if v2 else _REQUIRED
    headers = V2_HEADERS if v2 else VOCABULARY_HEADERS
    if sheet.max_column > 64:
        raise VocabularyValidationError("Слишком много столбцов. Используйте исходный шаблон.")

    columns = {}
    errors = []
    for cell in sheet[1]:
        if cell.value is None:
            continue
        raw = cell.value
        header = raw.strip() if isinstance(raw, str) else None
        if not header or header not in headers or header in columns:
            errors.append(f"Строка 1, столбец {cell.column}: неизвестный или повторяющийся заголовок.")
        else:
            columns[header] = cell.column

    for header in required:
        if header not in columns:
            errors.append(f"Строка 1: отсутствует столбец {header}.")
    if errors:
        return {"rows": [], "errors": errors, **({"version": 2} if v2 else {})}

    if sheet.max_row > _MAX_ROWS + 1:
        raise VocabularyValidationError("Файл должен содержать не более 1 000 строк данных.")

    header_positions = set(columns.values())
    rows = []
    senses = {}
    prompts = {}
    set_sizes = {}

    for line, row in enumerate(sheet.iter_rows(min_row=2), start=2):
        if v2 and all(cell.value is None for cell in row):
            continue
        row_errors = []

        for cell in row:
            if cell.value is None:
                continue
            index = cell.column
            if index not in header_positions:
                row_errors.append(f"Столбец {index} без заголовка.")
            elif cell.data_type == "f" or _cell_kind(cell) not in ("string", "number", "hyperlink"):
                row_errors.append(f"Столбец {index}: допустимы текст и числа. Формулы запрещены.")

        values = {}
        for header, index in columns.items():
            cell = sheet.cell(row=line, column=index)
            if cell.value is not None and _is_number_cell(cell) and header not in ("Day", "Unit", "Version"):
                row_errors.append(f"{header}: введите текст.")
            value = _read_cell_value(cell, header)
            if len(value) > (_LIMITS.get(header, 1000)):
                row_errors.append(f"{header}: значение слишком длинное.")
            if has_unsafe_chars(value, allow_newlines=header in _MULTILINE):
                row_errors.append(f"{header}: уберите управляющие и невидимые символы.")
            if not v2 and header in required and not value:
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

        if v2:
            _validate_v2(values, row_errors)
        answers = _variants(get("Alternative Answers EN" if v2 else "Alternative Answers"))
        if any(len(variant) > 120 for variant in answers):
            row_errors.append("Alternative Answers: каждый вариант не длиннее 120 символов.")

        if not row_errors:
            day = int(day_text)
            item = {
                "line": line,
                "level": get("Level"),
                "unit": get("Unit"),
                "day": day,
                "word": get("Word"),
                "translation": get("Translation RU" if v2 else "Translation"),
                "part_of_speech": get("Part of Speech"),
                "definition": get("Definition"),
                "example_1": get("Example 1"),
                "example_2": get("Example 2"),
                "alternative_answers": answers,
                "image": get("Image"),
                "audio": get("Audio"),
                "word_key": get("Word ID"),
                "sense_key": get("Sense ID"),
            }
            if cefr:
                item["cefr"] = cefr
            if v2:
                item["translations"] = {
                    lang.lower(): {"prompt": get(f"Translation {lang}"),
                                   "alternatives": _variants(get(f"Alternative Answers {lang}"))}
                    for lang in LANGUAGES
                }
                item["type"] = get("Type") or "word"
                item["version"] = int(get("Version")) if get("Version") else None
                item.update({field.lower(): get(field) for field in V2_DETAILS})

            identity = (item["word_key"], item["sense_key"])
            set_key = (item["level"], day)
            if v2:
                keys = [
                    (*set_key, lang, _prompt_key(get(f"Translation {lang}"), lang))
                    for lang in LANGUAGES
                    if get(f"Translation {lang}")
                ]
            else:
                keys = [(*set_key, "", item["translation"].lower())]

            previous_sense = senses.get(identity) if all(identity) else None
            if previous_sense:
                row_errors.append(f"Пара Word ID и Sense ID уже указана в строке {previous_sense}.")
            for key in keys:
                if key in prompts and not previous_sense:
                    label = f"Перевод {key[2]}" if v2 else "Перевод"
                    row_errors.append(f"{label} совпадает со строкой {prompts[key]} в том же дне и уровне.")
            if set_sizes.get(set_key, 0) >= 100:
                row_errors.append("В одном учебном дне допускается до 100 слов.")
            if not row_errors:
                rows.append(item)
                senses[identity] = line
                prompts.update(dict.fromkeys(keys, line))
                set_sizes[set_key] = set_sizes.get(set_key, 0) + 1

        errors.extend(f"Строка {line}: {error}" for error in row_errors)

    if not rows and not errors:
        errors.append("Добавьте хотя бы одну строку словаря.")
    return {"rows": rows, "errors": errors, **({"version": 2, "columns": list(columns)} if v2 else {})}
