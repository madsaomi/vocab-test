from datetime import timedelta
from io import BytesIO
from secrets import token_hex
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.dictionary.vocabulary_xlsx import TEMPLATE, V2_HEADERS
from apps.learning.views import _listening_audio, _word_language
from . import test_admin


class WordLanguageTests(SimpleTestCase):
    def test_language_and_no_english_recording_for_german(self):
        self.assertEqual([_word_language(p) for p in ("German A1", "Lektion 3 · noun", "Beginner", "Unit 1", None)],
                         ["de", "de", "en", "en", "en"])
        self.assertIsNotNone(_listening_audio("orange", None))
        self.assertIsNone(_listening_audio("orange", None, "de"))


@override_settings(PRONUNCIATION_PROVIDER="unconfigured")
class GermanLessonTests(TestCase):
    def setUp(self):
        class Fixture(test_admin.AdminPagesTests):
            password = token_hex(16)

        with connection.cursor() as cursor:
            admin, teacher, manager, self.student = (
                Fixture._create_account(cursor, f"de-{role}", role, role)
                for role in ("admin", "teacher", "manager", "student"))
        self.client.force_login(admin)
        book = load_workbook(TEMPLATE)
        for line, (word, forms, ru, kaa, alternatives) in enumerate((
            ("die Tür", "die Türen", "дверь · esik", "esik", "die Tuer"),
            ("orange", "", "оранжевый · qızǵılt sarı", "qızǵılt sarı", ""),
        ), 2):
            for header, value in {"Level": "German A1", "Unit": "Lektion 1", "Day": 1, "Word": word, "Forms": forms,
                                  "Translation RU": ru, "Translation KAA": kaa, "Part of Speech": "noun",
                                  "Alternative Answers EN": alternatives}.items():
                book["Словарь"].cell(line, V2_HEADERS.index(header) + 1, value or None)
        data = BytesIO()
        book.save(data)
        page = reverse("admin_vocabulary")
        preview = self.client.post(page, {"action": "preview", "file": SimpleUploadedFile("de.xlsx", data.getvalue())})
        published = self.client.post(page, {"action": "publish", "id": preview.context["import_id"]})
        self.assertEqual(published.context["committed"], 2)
        group = str(uuid4())
        self.client.post(reverse("admin_groups"), {
            "id": group, "mode": "create", "name": "Deutsch", "level": "German A1",
            "start": (timezone.localdate() - timedelta(days=7)).isoformat(), "teacher": str(teacher.pk), "manager": str(manager.pk),
            "students": [str(self.student.pk)], "prompt_language": "ru"})
        with connection.cursor() as cursor:
            # Enrolled a week ago, so day 1 is issued whatever weekday the test runs on.
            cursor.execute("update public.enrollments set enrolled_on=enrolled_on-7 where group_id=%s", [group])
            cursor.execute("set local session_replication_role=replica")  # versions are immutable otherwise
            cursor.execute("update public.word_versions set created_at=created_at - interval '30 days'")
            cursor.execute("set local session_replication_role=origin")

    def test_study_and_check_are_in_german(self):
        pupil = Client()
        pupil.force_login(self.student)
        study_url = pupil.get("/").context["main_task"]["item"]["primary"]["href"]
        study = pupil.get(study_url)
        self.assertContains(study, 'lang="de" class="word-entry-term"')
        self.assertContains(study, "die Türen")
        self.assertContains(study, "дверь · esik")
        self.assertNotContains(study, "/static/beginner/")
        check = study_url.replace("study", "check")
        self.assertContains(pupil.get(check), "по-немецки, вместе с артиклем")
        pupil.post(check, {"step": "start", "question": 0})
        verdicts = {}
        for question in (1, 2):
            page = pupil.get(check)
            self.assertContains(page, "Напишите по-немецки")
            self.assertContains(page, 'data-letter="ß"')
            prompt = page.context["state"]["prompt"]
            answer = "die Tuer" if "дверь" in prompt else "der orange"
            pupil.post(check, {"step": "write", "question": question, "answer": answer})
            verdicts[answer] = pupil.get(check, follow=True).context["state"]["verdict"]
            pupil.post(check, {"step": "next", "question": question})
        self.assertEqual(verdicts, {"die Tuer": "correct", "der orange": "incorrect"})

    def test_admin_lists_keep_languages_apart(self):
        groups = self.client.get(reverse("admin_groups")).context["groups"]
        self.assertEqual([g["language"] for g in groups], ["Немецкий"])
        page = self.client.get(reverse("admin_vocabulary"))
        self.assertContains(page, "Немецкий · German A1")
        self.assertEqual([u["unit"] for u in page.context["vocabulary"]["levels"][0]["rows"]], ["Lektion 1"])

    def test_level_is_only_visible_to_its_student(self):
        pupil = Client()
        pupil.force_login(self.student)
        pupil.get("/")
        with connection.cursor() as cursor:
            cursor.execute("select id from public.assignments where student_id=%s", [self.student.pk])
            target, = cursor.fetchone()
            cursor.execute("select public.my_assignment_level(%s)", [target])
            self.assertIsNone(cursor.fetchone()[0])
            cursor.execute("select has_function_privilege('anon','public.my_assignment_level(uuid)','execute')")
            self.assertFalse(cursor.fetchone()[0])
