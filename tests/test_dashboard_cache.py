from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import Account


class DashboardCacheTests(TestCase):
    def student(self):
        uid = uuid4()
        email = f"{uid}@example.test"
        with connection.cursor() as cursor:
            cursor.execute("insert into auth.users(id,email) values (%s,%s)", [uid, email])
            cursor.execute("insert into public.profiles(id,display_name,active) values (%s,'Student',true)", [uid])
            cursor.execute("insert into public.user_roles(user_id,role) values (%s,'student')", [uid])
        user = Account.objects.create(id=uid, username=email, email=email, display_name="Student")
        self.client.force_login(user)
        return uid

    def dashboard(self, *, hit):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        sql = [query["sql"] for query in queries]
        self.assertTrue(any("public.my_daily_work()" in query for query in sql))
        self.assertTrue(any("public.dashboard_review()" in query for query in sql))
        self.assertEqual(sum("public.my_progress_overview()" in query for query in sql), 0 if hit else 1)
        return response.context["progress"]

    def test_warm_cache_cannot_bypass_role_revocation(self):
        uid = self.student()
        self.dashboard(hit=False)
        self.dashboard(hit=True)
        with connection.cursor() as cursor:
            cursor.execute("update public.user_roles set role='teacher' where user_id=%s", [uid])
        page = self.client.get("/")
        self.assertEqual(page.status_code, 302, page.headers)
        self.assertNotContains(page, "Прогноз повторений", status_code=302)

    def test_repeat_visit_reuses_progress_until_settings_change(self):
        self.student()
        original = self.dashboard(hit=False)
        self.assertEqual(self.dashboard(hit=True), original)
        self.student()
        self.dashboard(hit=False)
        with connection.cursor() as cursor:
            cursor.execute("update public.review_settings set short_minutes=75")
        self.assertEqual(self.dashboard(hit=False)["stages"][0]["label"], "75 мин")

    def test_student_writes_invalidate_progress_and_other_users_never_share_it(self):
        uid = self.student()
        self.dashboard(hit=False)
        with connection.cursor() as cursor:
            cursor.execute("""
                insert into public.vocabulary_imports(owner_id,file_hash,rows,committed_at)
                values (%s, repeat('a',64), '[]', now()) returning id
            """, [uid])
            batch, = cursor.fetchone()
            cursor.execute("insert into public.word_senses(word_key,sense_key) values ('apple','primary') returning id")
            sense, = cursor.fetchone()
            cursor.execute("""
                insert into public.word_versions(sense_id,version,import_id,content)
                values (%s,1,%s,'{"word":"apple","translation":"Яблоко","level":"Beginner","day":1}') returning id
            """, [sense, batch])
            version, = cursor.fetchone()
            cursor.execute("""
                insert into public.learner_word_state(student_id,sense_id,word_version_id)
                values (%s,%s,%s)
            """, [uid, sense, version])
            self.assertEqual(self.dashboard(hit=False)["in_progress"], 1)
            cursor.execute("""
                insert into public.review_history(student_id,sense_id,word_version_id,source_kind,
                    source_key,checked_at,verdict,stage_before,stage_after)
                values (%s,%s,%s,'review','first',now(),'correct',0,0)
            """, [uid, sense, version])
        self.assertTrue(self.dashboard(hit=False)["activity"])
        self.assertEqual(self.dashboard(hit=True)["in_progress"], 1)
        self.student()
        self.assertEqual(self.dashboard(hit=False)["in_progress"], 0)
