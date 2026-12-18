"""Map the versioned dictionary to the same workbook for preview and export."""
from collections import Counter
from io import BytesIO
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZipFile

from openpyxl import load_workbook

from apps.dictionary.vocabulary_xlsx import (
    LANGUAGES, TEMPLATE, V2_HEADERS, _MAX_FILE, _MAX_ROWS, _prompt_key,
    _inspect_archive, v2_publication_errors, VocabularyValidationError,
)

FIELDS = {
    "Level": "level", "Unit": "unit", "Day": "day", "Word": "word",
    "Part of Speech": "part_of_speech", "Type": "type", "Definition": "definition",
    "Example 1": "example_1", "Example 2": "example_2", "Alternative Answers EN": "alternative_answers",
    "CEFR": "cefr", "IPA": "ipa", "Forms": "forms", "Synonyms": "synonyms",
    "Antonyms": "antonyms", "Collocations": "collocations", "Image": "image", "Audio": "audio",
    "Word ID": "word_key", "Sense ID": "sense_key", "Version": "version",
}


def cells(row):
    values = {header: row.get(key) or "" for header, key in FIELDS.items()}
    values["Type"] = values["Type"] or "word"
    values["Alternative Answers EN"] = " | ".join(row.get("alternative_answers") or [])
    for lang in LANGUAGES:
        translation = row["translations"].get(lang.lower(), {})
        values[f"Translation {lang}"] = translation.get("prompt", "")
        values[f"Alternative Answers {lang}"] = " | ".join(translation.get("alternatives") or [])
    return values


def _export_part(rows):
    book = load_workbook(TEMPLATE)
    sheet = book["Словарь"]
    for line, row in enumerate(rows, 2):
        values = cells(row)
        for index, header in enumerate(V2_HEADERS, 1):
            value = values[header]
            if value == "":
                continue
            cell = sheet.cell(line, index, value)
            if isinstance(value, str):
                # Never let a term or an example become an Excel formula or error.
                cell.data_type = "s"
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def export_dictionary(rows):
    parts = []

    def append_part(batch):
        data = _export_part(batch)
        try:
            if len(data) > _MAX_FILE:
                raise VocabularyValidationError("Слишком большой файл.")
            _inspect_archive(data)
        except VocabularyValidationError:
            if len(batch) < 2:
                raise
            middle = len(batch) // 2
            append_part(batch[:middle])
            append_part(batch[middle:])
        else:
            parts.append(data)

    for start in range(0, len(rows) or 1, _MAX_ROWS):
        append_part(rows[start:start + _MAX_ROWS])
    if len(parts) == 1:
        return parts[0], "xlsx"
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for index, part in enumerate(parts, 1):
            archive.writestr(f"Stanford_{index:03d}.xlsx", part)
    return output.getvalue(), "zip"


def _preserve_omitted(row, previous, columns):
    for header, key in FIELDS.items():
        if header not in columns and key in previous:
            row[key] = previous[key]
    for lang in LANGUAGES:
        if f"Alternative Answers {lang}" not in columns:
            old = previous["translations"].get(lang.lower(), {})
            row["translations"][lang.lower()]["alternatives"] = old.get("alternatives", [])


def _identity(row):
    return row["word_key"], row["sense_key"]


def _check_result(rows, touched, errors):
    prompts = {}
    sizes = Counter()
    for row in rows:
        day = row["level"], row["day"]
        if day not in touched:
            continue
        sizes[day] += 1
        if sizes[day] == 101:
            errors.append(f"{day[0]}, день {day[1]}: с учётом базы получится больше 100 слов.")
        for lang, translation in row["translations"].items():
            if not translation["prompt"]:
                continue  # Uzbek is optional; empty prompts never clash.
            key = (*day, lang, _prompt_key(translation["prompt"], lang.upper()))
            if key in prompts:
                other = prompts[key]
                line = row.get("line") or other.get("line")
                prefix = f"Строка {line}. " if line else ""
                errors.append(f"{prefix}Повтор перевода {lang.upper()} для «{row['word']}» и «{other['word']}». "
                              "Уточните значение или исправьте строку из выгрузки.")
            prompts[key] = row


def prepare_import(parsed, snapshot, digest):
    current = {_identity(row): row for row in snapshot}
    words = {row["word_key"]: row["word"] for row in snapshot}
    changes, preview, errors = [], [], []
    touched = set()
    for row in parsed["rows"]:
        line = row["line"]
        if not row["sense_key"]:
            if row["word_key"] and words.get(row["word_key"]) != row["word"]:
                errors.append(f"Строка {line}. Word ID не соответствует слову в базе.")
                continue
            # Same source file and line give the same keys across administrators.
            for key in ("word_key", "sense_key"):
                if not row[key]:
                    row[key] = str(uuid5(NAMESPACE_URL, f"stanford:{digest}:{line}:{key}"))
        identity = _identity(row)
        previous = current.get(identity)
        if previous is None and row["version"] is not None:
            errors.append(f"Строка {line}. Пара Word ID и Sense ID не найдена. Скачайте свежую выгрузку.")
            continue
        before = {}
        if previous:
            _preserve_omitted(row, previous, parsed["columns"])
            before = cells(previous)
        after = cells(row)
        diff = [(h, before.get(h), after[h]) for h in V2_HEADERS[:-3] if before.get(h) != after[h]]
        if previous and diff:
            if row["version"] != previous["version"]:
                errors.append(f"Строка {line}. Текущая версия слова «{row['word']}» — {previous['version']}. "
                              "Скачайте свежую выгрузку.")
                continue
            issues = v2_publication_errors(after)
            if issues:
                errors.extend(f"Строка {line}: {issue}" for issue in issues)
                continue
        if diff:
            changes.append(row)
            current[identity] = row
            touched.add((row["level"], row["day"]))
        status = "Изменено" if diff else "Без изменений"
        if not previous:
            status = "Новое значение для " + row["word_key"] if row["word_key"] in words else "Новое"
        preview.append(dict(row, status=status, differences=diff if previous else []))
    _check_result(current.values(), touched, errors)
    return preview, changes, errors
