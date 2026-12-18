from io import BytesIO
from zipfile import ZipFile

from django.test import SimpleTestCase
from openpyxl import load_workbook

from apps.dictionary.dictionary_exchange import export_dictionary, prepare_import
from apps.dictionary.vocabulary_xlsx import (
    TEMPLATE, V2_CHOICES, V2_HEADERS, VocabularyValidationError, read_vocabulary,
)


class DictionaryTemplateTests(SimpleTestCase):
    def setUp(self):
        self.book = load_workbook(TEMPLATE)
        self.sheet = self.book.active

    def save(self):
        stream = BytesIO()
        self.book.save(stream)
        return stream.getvalue()

    def record(self, index=0):
        values = ["Beginner", "Unit 1", index // 100 + 1, f"word {index}",
                  f"слово {index}", f"uz {index}", f"kaa {index}", "noun"]
        for column, value in enumerate(values, 1):
            self.sheet.cell(index + 2, column, value)

    def test_saved_template(self):
        self.assertEqual(self.book.sheetnames, ["Словарь", "Инструкция", "Справочники"])
        self.assertEqual([c.value for c in self.sheet[1]], V2_HEADERS)
        self.assertEqual(self.sheet.freeze_panes, "E2")
        self.assertEqual(self.sheet.auto_filter.ref, "A1:AA1001")
        self.assertEqual(len(self.sheet.conditional_formatting), 1)
        options = [*V2_CHOICES.values(), ("A1", "A2", "B1", "B2", "C1", "C2")]
        lists = [d for d in self.sheet.data_validations.dataValidation if d.type == "list"]
        self.assertEqual(len(lists), 4)
        for dv, choices, column in zip(lists, options, "AHIQ"):
            self.assertTrue(dv.showErrorMessage)
            self.assertIn(column + "1001", dv)
            name, cells = next(self.book.defined_names[dv.formula1].destinations)
            self.assertEqual(tuple(row[0].value for row in self.book[name][cells]), choices)
        self.assertEqual(read_vocabulary(TEMPLATE.read_bytes())["rows"], [])

    def test_examples_and_separate_variants(self):
        self.record()
        self.record(1)
        self.sheet["M2"] = "color | colour | color"
        self.sheet["P2"] = "suw | úy"
        parsed = read_vocabulary(self.save())
        self.assertEqual(parsed["errors"], [])
        first, second = parsed["rows"]
        self.assertEqual(first["alternative_answers"], ["color", "colour"])
        self.assertEqual(first["translations"]["kaa"]["alternatives"], ["suw", "úy"])
        self.assertEqual(second["type"], "word")

    def test_errors_include_field_and_line(self):
        self.record()
        self.record(1)
        self.sheet["G3"] = " KAA   0 "
        self.record(2)
        self.sheet["F4"] = None  # Uzbek is optional: lessons run in Russian and Karakalpak.
        self.sheet["G4"] = None
        self.sheet["H4"] = "typo"
        self.sheet["C4"] = 0
        self.sheet["I4"] = "=1+1"
        errors = " ".join(read_vocabulary(self.save())["errors"])
        for message in ("Строка 3: Перевод KAA", "Строка 4", "Translation KAA", "Part of Speech", "Day", "Формулы"):
            self.assertIn(message, errors)
        self.assertNotIn("Translation UZ", errors)

    def test_helpers_are_checked(self):
        self.book["Инструкция"]["A1"] = "v3"
        with self.assertRaises(VocabularyValidationError):
            read_vocabulary(self.save())
        self.book["Инструкция"]["A1"] = "Stanford Dictionary v2.0"
        self.book["Справочники"]["A2"] = "=1+1"
        with self.assertRaises(VocabularyValidationError):
            read_vocabulary(self.save())

    def test_limits(self):
        for index in range(1000):
            self.record(index)
        self.assertEqual(len(read_vocabulary(self.save())["rows"]), 1000)
        self.sheet["C102"] = 1
        self.assertIn("100 слов", str(read_vocabulary(self.save())["errors"]))
        self.record(1000)
        with self.assertRaises(VocabularyValidationError):
            read_vocabulary(self.save())

    def test_large_export_is_split_into_importable_books(self):
        self.record()
        row = read_vocabulary(self.save())["rows"][0]
        records = [
            dict(row, word_key=str(n), sense_key="main", version=1, day=n+1)
            for n in range(1001)
        ]
        data, ext = export_dictionary(records)
        self.assertEqual(ext, "zip")
        with ZipFile(BytesIO(data)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            for name, size in zip(archive.namelist(), [1000, 1]):
                parsed = read_vocabulary(archive.read(name))
                self.assertEqual(parsed["errors"], [])
                self.assertEqual(len(parsed["rows"]), size)
                self.assertEqual(prepare_import(parsed, records, "test")[1:], ([], []))
