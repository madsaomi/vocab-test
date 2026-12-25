from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from apps.pronunciation.service import provider_configured
from . import test_skeptic_redesign as fixture


class LearningReviewJourneyTests(fixture.SkepticBase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        login = reverse("login")
        self.client.get(login)
        self.assertEqual(self.post(login, {"username": self.s_check.username, "password": self.password}).status_code, 302)
        self.aid = self.assignment_of(self.s_check)
        self.check = reverse("check", args=[self.aid])
        self.followup = reverse("followup", args=[self.aid])
        self.review = reverse("review")
        # Only A1-B1 converge to mastered; the generic fixture omits CEFR.
        with connection.cursor() as cursor:
            cursor.execute("update public.word_versions set content=content || '{\"cefr\":\"A1\"}'::jsonb")

    def post(self, url, data=None):
        return self.client.post(url, data or {}, HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value)

    def drive(self, url, wrong=0, followup=False):
        missed = []
        for _ in range(80):
            page = self.client.get(url, follow=True)
            self.assertEqual(page.status_code, 200)
            phase, state = page.context["phase"], page.context["state"]
            if phase == "result":
                return state, missed
            data = {"question": state.get("question", 0)}
            if followup:
                data["round_number"] = page.context["round_number"]
            if phase == "ready":
                data.update(step="start", question=0)
            elif phase == "retake_ready":
                data.update(step="start_retake", question=0)
            elif phase in ("question", "correction_question"):
                answer = fixture.WORDS[state["prompt"]]
                tries = state.get("attempts") or 0
                if phase == "question" and (tries or len(missed) < wrong):
                    if not tries:
                        missed.append(answer)
                    answer = f"unrecognized {tries}"  # three different misses use up the tries
                self.assertNotIn("expected", state)
                data.update(step=page.context["write_step"], answer=answer)
            elif phase in ("feedback", "correction_feedback"):
                data["step"] = page.context["next_step"]
            elif phase == "pronunciation":
                self.assertTrue(provider_configured(), "voice is off, the step must be skipped")
                data["step"] = "unavailable"
            else:
                self.fail(f"Unhandled phase {phase}")
            self.assertEqual(self.post(url, data).status_code, 302)
        self.fail("Learner walk did not finish")

    def review_card(self):
        return self.client.get(reverse("today")).context["review"]

    def empty(self):
        result = self.post(self.review)
        self.assertIn("notice=review_empty", result.url)

    def begin_correction(self, round_number):
        self.assertEqual(self.post(self.followup, {
            "step": "start_correction", "round_number": round_number, "question": 0
        }).status_code, 302)

    def move_due_dates(self, minutes, word=None):
        with connection.cursor() as cursor:
            cursor.execute("""
                update public.learner_word_state st
                set next_due_at=now() + make_interval(mins=>%s)
                from public.word_senses senses
                where st.student_id=%s and st.sense_id=senses.id and st.next_due_at is not null
                  and (%s::text is null or senses.word_key='staff-' || %s::text)
            """, [minutes, self.s_check.pk, word, word])

    def snapshot(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                select jsonb_agg(to_jsonb(q) order by question)::text
                from public.assignment_check_questions q where assignment_id=%s
            """, [self.aid])
            return cursor.fetchone()[0]

    def word_state(self, word):
        with connection.cursor() as cursor:
            cursor.execute("""
                select stage,weak,independent_successes,next_interval,mastered_at,
                    next_due_at > now()
                from public.learner_word_state st join public.word_senses ws on ws.id=st.sense_id
                where st.student_id=%s and ws.word_key=%s
            """, [self.s_check.pk, "staff-" + word])
            return cursor.fetchone()

    def history_count(self, word, source):
        with connection.cursor() as cursor:
            cursor.execute("""
                select count(*) from public.review_history h join public.word_senses s on s.id=h.sense_id
                where h.student_id=%s and h.source_kind=%s and s.word_key=%s
            """, [self.s_check.pk, source, "staff-" + word])
            return cursor.fetchone()[0]

    def test_dashboard_agrees_with_eligibility_for_blocked_and_mixed_queue(self):
        result, _ = self.drive(self.check, wrong=3)
        self.assertFalse(result["passed"])
        self.move_due_dates(15)
        self.assertIsNone(self.review_card()["next_due_at"])
        self.move_due_dates(-1)
        self.empty()
        self.assertEqual(self.review_card()["due_count"], 0)

        with connection.cursor() as cursor:
            cursor.execute("""
                insert into public.word_senses(word_key,sense_key)
                values('journey-unblocked','primary') returning id
            """)
            sense = cursor.fetchone()[0]
            cursor.execute("""
                insert into public.word_versions(sense_id,version,import_id,content)
                select %s,1,v.import_id,v.content || '{"word":"lantern","translation":"unblocked lantern"}'::jsonb
                from public.word_versions v limit 1 returning id
            """, [sense])
            version = cursor.fetchone()[0]
            cursor.execute("""
                insert into public.learner_word_state(student_id,sense_id,word_version_id,next_due_at,next_interval)
                values(%s,%s,%s,now()+interval '2 hours','2h')
            """, [self.s_check.pk,sense,version])

        mixed = self.review_card()
        self.assertEqual(mixed["due_count"], 0)
        self.assertIsNotNone(mixed["next_due_at"])
        with connection.cursor() as cursor:
            cursor.execute("update public.learner_word_state set next_due_at=now()-interval '1 minute' where sense_id=%s", [sense])
        self.assertEqual(self.review_card()["due_count"], 1)
        session = self.post(self.review).url
        self.assertIn("/review/", session)
        current = self.client.get(session).context["state"]
        self.assertEqual(current["prompt"], "unblocked lantern")
        self.assertEqual(current["total"], 1)

    @override_settings(PRONUNCIATION_PROVIDER="unconfigured")
    def test_voice_off_skips_the_step_in_check_retake_and_review(self):
        self.assertNotContains(self.client.get(self.check), "микрофон")
        self.test_correction_retake_and_timed_independent_review_keep_first_result()

    def test_correction_retake_and_timed_independent_review_keep_first_result(self):
        result, missed = self.drive(self.check, wrong=3)
        self.assertFalse(result["passed"])
        first = self.snapshot()
        self.begin_correction(1)
        wrong_retake, _ = self.drive(self.followup, wrong=3, followup=True)
        self.assertFalse(wrong_retake["passed"])
        self.assertEqual(wrong_retake["first_correct"], result["correct"])
        self.assertEqual(self.snapshot(), first)
        self.move_due_dates(-1)
        self.empty()
        self.assertEqual(self.review_card()["due_count"], 0)
        self.begin_correction(2)
        passed, _ = self.drive(self.followup, followup=True)
        self.assertTrue(passed["passed"])
        self.assertEqual(passed["first_correct"], result["correct"])
        self.assertEqual(self.snapshot(), first)
        word = missed[0]
        before = self.word_state(word)
        self.assertEqual(before, (0, True, 0, "2h", None, True))
        self.assertEqual(self.history_count(word,"initial"), 1)
        self.assertEqual(self.history_count(word,"retake"), 2)
        self.move_due_dates(3600)
        self.empty()
        self.assertEqual(self.review_card()["due_count"], 0)
        intruder = Client()
        intruder.force_login(self.s_other)
        for url in (self.check,self.followup):
            self.assertEqual(intruder.get(url).status_code, 404)

        for attempt, next_interval in enumerate(("2d","7d","30d",None),1):
            self.move_due_dates(-1,word)
            self.assertEqual(self.review_card()["due_count"], 1)
            session = self.post(self.review).url
            self.assertIn("/review/", session)
            self.assertEqual(intruder.get(session).status_code, 404)
            review, _ = self.drive(session)
            self.assertEqual(review["correct"],1)
            # Replayed final submission / page reload cannot advance progress twice.
            self.post(session,{"step":"next","question":1})
            self.assertEqual(self.client.get(session).context["phase"],"result")
            state=self.word_state(word)
            self.assertEqual(state[1:4],(False,attempt,next_interval))
            self.assertEqual(self.history_count(word,"review"),attempt)
            self.assertEqual(self.review_card()["due_count"],0)
        self.assertIsNotNone(state[4])
        self.assertEqual(self.review_card()["mastered_count"],1)
        self.assertEqual(self.snapshot(),first)
