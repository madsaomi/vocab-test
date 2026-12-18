from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from apps.dictionary.vocabulary_xlsx import TEMPLATE
from openpyxl import load_workbook

from .test_skeptic_redesign import SkepticBase


class DictionaryLanguagesTests(SkepticBase):
    def test_legacy_prompt_is_frozen_and_not_used_as_other_languages(self):
        with connection.cursor() as c:
            c.execute("""
                select i.word_version_id, t.prompt, v.content->>'translation', t.alternatives
                from public.assignment_items i join public.assignments a on a.id=i.assignment_id
                join public.word_versions v on v.id=i.word_version_id
                join public.word_version_translations t
                  on t.word_version_id=v.id and t.language_code=i.prompt_language
                where a.student_id=%s and i.prompt_language='ru' limit 1
            """, [self.s_debt.pk])
            version, prompt, old_prompt, alternatives = c.fetchone()
            self.assertEqual(prompt, old_prompt)
            self.assertEqual(alternatives, [])
            with self.assertRaises(IntegrityError), transaction.atomic():
                c.execute("update public.assignment_items set prompt_language='kaa' where word_version_id=%s",
                          [version])
            c.execute("""
                insert into public.word_version_translations(word_version_id, language_code, prompt)
                values (%s, 'kaa', 'test-kaa'), (%s, 'uz', 'test-uz')
            """, [version, version])
            c.execute("update public.profiles set prompt_language='kaa' where id=%s", [self.s_debt.pk])
            c.execute("select distinct prompt_language from public.assignment_items where word_version_id=%s",
                      [version])
            self.assertEqual(c.fetchall(), [('ru',)])
            with self.assertRaises(IntegrityError), transaction.atomic():
                c.execute("update public.word_version_translations set prompt='changed' where word_version_id=%s",
                          [version])

    def test_review_questions_reference_the_original_prompt(self):
        self.login(self.s_review)
        self.assertEqual(self.client.post(reverse("review")).status_code, 302)
        with connection.cursor() as c:
            c.execute("""
                select q.prompt_language, t.prompt, v.content->>'translation'
                from public.review_session_questions q
                join public.review_sessions s on s.id=q.session_id
                join public.word_versions v on v.id=q.word_version_id
                join public.word_version_translations t
                  on t.word_version_id=v.id and t.language_code=q.prompt_language
                where s.student_id=%s
            """, [self.s_review.pk])
            rows = c.fetchall()
            self.assertTrue(rows)
            for language, prompt, original in rows:
                self.assertEqual((language, prompt), ("ru", original))

    def test_publish_without_uzbek_keeps_karakalpak_and_transcription(self):
        book = load_workbook(TEMPLATE)
        sheet = book["Словарь"]
        head = {c.value: c.column for c in sheet[1] if c.value}
        row = {"Level": "Beginner", "Unit": "Unit 1", "Day": 900, "Word": "alphabet",
               "Translation RU": "алфавит", "Translation KAA": "álipbe", "Part of Speech": "noun", "IPA": "/'ælfəbet/"}
        for key, value in row.items():
            sheet.cell(2, head[key], value)
        stream = BytesIO()
        book.save(stream)
        self.login(self.admin)
        url = reverse("admin_vocabulary")
        upload = SimpleUploadedFile("beginner.xlsx", stream.getvalue())
        preview = self.client.post(url, {"action": "preview", "file": upload})
        import_id = preview.context["import_id"]
        self.client.post(url, {"action": "publish", "id": import_id})
        with connection.cursor() as c:
            c.execute("""
                select v.content->>'ipa', array_agg(t.language_code order by t.language_code)
                from public.word_versions v join public.word_version_translations t on t.word_version_id=v.id
                where v.import_id=%s group by v.id
            """, [import_id])
            self.assertEqual(c.fetchall(), [("/'ælfəbet/", ["kaa", "ru"])])
