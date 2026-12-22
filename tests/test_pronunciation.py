import hmac
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.http import Http404
from django.middleware.csrf import get_token
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.pronunciation import service as pronunciation
from apps.pronunciation.homophones import HOMOPHONE_GROUPS
from apps.core.db import RateLimited
from apps.accounts.models import Account


@override_settings(PRONUNCIATION_PROVIDER="unconfigured", PRONUNCIATION_SIGNING_SECRET="")
class PronunciationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.student = Account(
            id=uuid4(),
            username="pronunciation@example.test",
            email="pronunciation@example.test",
            display_name="Ученик",
        )
        cls.student.set_password(cls.password)
        cls.student.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                [cls.student.pk, cls.student.email],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                [cls.student.pk, cls.student.display_name],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student')",
                [cls.student.pk],
            )

    def setUp(self):
        self.session_id = uuid4()
        self.form = {
            "session_kind": "check",
            "session_id": str(self.session_id),
            "round_number": "0",
            "question": "1",
            "attempt_key": str(uuid4()),
        }
        self.result = {
            "finalized": True,
            "final_status": "unavailable",
            "attempts_used": 1,
            "max_attempts": 4,
            "reference_audio": None,
        }

    def login(self, client=None):
        client = client or self.client
        self.assertTrue(client.login(username=self.student.username, password=self.password))

    def post(self, client=None, headers=None, **fields):
        return (client or self.client).post(
            pronunciation.ENDPOINT, {**self.form, **fields}, **(headers or {}),
        )

    @staticmethod
    def audio(size=32):
        return SimpleUploadedFile("recording.webm", b"a" * size, "audio/webm")

    def test_anonymous(self):
        self.assertEqual(self.post(unavailable_reason="no_mic").status_code, 401)

    def test_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.login(client)
        with patch("apps.api.views.rpc") as rpc:
            self.assertEqual(self.post(client=client, unavailable_reason="no_mic").status_code, 403)
        rpc.assert_not_called()

        request = RequestFactory().get("/")
        token = get_token(request)
        client.cookies["csrftoken"] = request.META["CSRF_COOKIE"]
        with patch("apps.api.views.rpc", side_effect=[{"attempts_used": 0}, self.result]):
            response = self.post(
                client=client, headers={"HTTP_X_CSRFTOKEN": token}, unavailable_reason="no_mic",
            )
        self.assertEqual(response.status_code, 200)

    def test_unowned_assignment(self):
        self.login()
        self.assertEqual(self.post(unavailable_reason="no_mic").status_code, 403)

    def test_invalid_payload_and_empty_audio(self):
        self.login()
        self.assertEqual(self.post(question="0").status_code, 400)
        self.assertEqual(self.post(attempt_key="bad").status_code, 400)
        with patch("apps.api.views.rpc", return_value={"attempts_used": 0}):
            self.assertEqual(self.post(audio=self.audio(0)).status_code, 400)

    def test_limits(self):
        self.login()
        with patch("apps.api.views.rpc") as rpc:
            self.assertEqual(
                self.post(audio=self.audio(pronunciation.MAX_AUDIO_BYTES + 1)).status_code, 413,
            )
            self.assertEqual(
                self.post(audio=self.audio(pronunciation.MAX_REQUEST_BYTES)).status_code, 413,
            )
        rpc.assert_not_called()

        with patch("apps.api.views.rpc", side_effect=RateLimited(17)):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "17")

    @override_settings(DEBUG=False, PRONUNCIATION_PROVIDER="mock")
    def test_disabled_provider_records_unavailable_without_fetching_word(self):
        self.login()
        with patch("apps.api.views.rpc", side_effect=[{"attempts_used": 0}, self.result]) as rpc:
            response = self.post(audio=self.audio(), mock_hint="issue")
        self.assertEqual(response.json(), self.result)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(rpc.await_count, 2)
        recorded = rpc.await_args.kwargs
        self.assertEqual(recorded["status"], "unavailable")
        self.assertEqual(recorded["reason"], "provider_not_configured")
        self.assertIsNone(recorded["signature"])

    def test_mock_provider_requires_signing_key(self):
        self.login()
        with override_settings(DEBUG=True, PRONUNCIATION_PROVIDER="mock"):
            with patch("apps.api.views.rpc", return_value={"attempts_used": 0}) as rpc:
                response = self.post(audio=self.audio())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(rpc.await_count, 1)

    def test_mock_provider_signs_the_recorded_result(self):
        self.login()
        secret = uuid4().hex
        result = dict(self.result, finalized=False, final_status=None)
        with override_settings(
            DEBUG=True, PRONUNCIATION_PROVIDER="mock", PRONUNCIATION_SIGNING_SECRET=secret,
        ):
            with patch(
                "apps.api.views.rpc", side_effect=[{"attempts_used": 0}, "apple", result],
            ) as rpc:
                response = self.post(audio=self.audio(), mock_hint="issue")
        self.assertEqual(response.json(), result)
        word_call, attempt_call = rpc.await_args_list[1:]
        self.assertEqual(word_call.args[1], "pronunciation_expected_word")
        self.assertEqual(attempt_call.args[1], "record_pronunciation_attempt")
        attempt = attempt_call.kwargs
        self.assertEqual(attempt["status"], "issue")
        self.assertEqual(attempt["confidence"], Decimal("0.450"))
        self.assertEqual(attempt["attempt_key"], (self.form["attempt_key"], "uuid"))
        payload = "\n".join((
            "pronunciation-attempt-v1", str(self.student.pk), "check", str(self.session_id),
            "0", "1", "1", "issue", "0.450", b"mock".hex(), b"mock-v1".hex(),
            b"pronunciation_issue".hex(), str(attempt["issued_at"]),
        ))
        expected_signature = hmac.digest(secret.encode(), payload.encode(), "sha256").hex()
        self.assertTrue(hmac.compare_digest(attempt["signature"], expected_signature))
        self.assertNotContains(response, "apple")

    def decide(self, entry, *heard):
        alternatives = [{"words": text.split(), "conf": confidence} for text, confidence in heard]
        return pronunciation.decide_pronunciation(
            pronunciation.expected_words(entry), [], alternatives, "test",
        )

    def test_low_confidence_is_not_a_pronunciation_issue(self):
        outcome = self.decide("apple", ("apple", 0.59))
        self.assertEqual((outcome.status, outcome.reason), ("unavailable", "low_confidence"))
        self.assertEqual(self.decide("apple", ("apple", 0.6)).status, "correct")
        self.assertEqual(self.decide("apple", ("maple", 0.2)).reason, "different_word")

    def test_silence_is_not_a_pronunciation_issue(self):
        silent_wav = pronunciation.evaluate_vosk("http://vosk.test", "apple", b"0" * 44, "audio/wav")
        for outcome in (self.decide("apple"), self.decide("apple", ("the", 1.0)), silent_wav):
            self.assertEqual((outcome.status, outcome.reason), ("unavailable", "no_speech"))
        self.assertEqual(self.decide("the", ("the", 1.0)).status, "correct")
        self.assertEqual(self.decide("apple", ("the map", 1.0)).reason, "different_word")

    def test_words_that_sound_the_same_are_accepted(self):
        for entry, heard in (
            ("weather", "whether"), ("red", "read"), ("two", "to"), ("colour", "color"),
        ):
            with self.subTest(entry=entry):
                self.assertEqual(self.decide(entry, (heard, 0.9)).status, "correct")
        self.assertEqual(self.decide("write a letter", ("um right a letter", 0.9)).status, "correct")
        for entry, heard in (("read", "red"), ("ship", "sheep"), ("weather", "water")):
            with self.subTest(entry=entry):
                self.assertEqual(self.decide(entry, (heard, 0.9)).reason, "different_word")

    def test_spellings_of_one_sound_add_up(self):
        outcome = self.decide("two", ("two", 0.48), ("to", 0.37), ("too", 0.14), ("tue", 0.01))
        self.assertEqual((outcome.status, outcome.confidence), ("correct", 0.99))
        outcome = self.decide("ship", ("sheep", 0.55), ("ship", 0.45))
        self.assertEqual((outcome.status, outcome.reason), ("issue", "different_word"))

    def test_homophone_groups_do_not_overlap(self):
        words = [word for group in HOMOPHONE_GROUPS for word in group]
        self.assertEqual(len(words), len(set(words)))

    def test_unsure_result_tells_the_page_to_offer_a_retry(self):
        self.login()
        result = dict(self.result, finalized=False, final_status=None)
        unsure = pronunciation.unavailable("low_confidence")
        with override_settings(
            DEBUG=True, PRONUNCIATION_PROVIDER="mock", PRONUNCIATION_SIGNING_SECRET=uuid4().hex,
        ):
            with patch("apps.pronunciation.service.evaluate", return_value=unsure):
                with patch("apps.api.views.rpc", side_effect=[{"attempts_used": 0}, "apple", result]):
                    response = self.post(audio=self.audio())
        self.assertEqual(response.json(), {**result, "unsure": True})

    def test_tampering_invalidates_the_signature(self):
        outcome = pronunciation.Outcome("issue", 0.45, "pronunciation_issue", "mock", "mock-v1")
        arguments = (self.student.pk, "check", self.session_id, 0, 1, 1)
        issued_at = pronunciation.issued_at_ms()
        with override_settings(PRONUNCIATION_SIGNING_SECRET=uuid4().hex):
            signature = pronunciation.sign(
                pronunciation.canonical_attempt(*arguments, outcome, issued_at),
            )
            altered = pronunciation.sign(pronunciation.canonical_attempt(
                *arguments, replace(outcome, status="correct"), issued_at,
            ))
        self.assertFalse(hmac.compare_digest(signature, altered))

    def test_api_maps_database_signature_rejection(self):
        self.login()
        error = Http404()
        cause = RuntimeError()
        cause.diag = SimpleNamespace(message_primary="pronunciation_signature_invalid")
        error.__cause__ = cause
        with patch("apps.api.views.rpc", side_effect=[{"attempts_used": 0}, error]):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": "pronunciation_signature_rejected"})

    @patch("apps.learning.views.provider_configured", new=lambda: True)
    def test_check_pronunciation_context_does_not_disclose_expected_word_or_audio(self):
        self.login()
        state = {
            "phase": "pronunciation",
            "question": 1,
            "total": 2,
            "prompt": "яблоко",
            "answer": "appl",
        }
        restore = {
            "attempts_used": 0,
            "max_attempts": 4,
            "issue_recorded": False,
            "audio": "https://example.test/hidden-reference.wav",
            "word": "hidden-expected-word",
        }
        with patch("apps.learning.views.rpc", return_value=state):
            with patch("apps.pronunciation.service.rpc", return_value=restore):
                response = self.client.get(reverse("check", args=[self.session_id]))
        self.assertContains(response, "яблоко")
        self.assertNotContains(response, "hidden-expected-word")
        self.assertNotContains(response, "hidden-reference.wav")
        context = response.context["pronunciation"]
        self.assertEqual(context["endpoint"], pronunciation.ENDPOINT)
        self.assertEqual(context["fields"]["session_id"], str(self.session_id))
        self.assertEqual(context["restore"], {
            "attempts_used": 0, "max_attempts": 4, "issue_recorded": False, "audio": None,
        })

    def test_restore_rate_limit_keeps_check_fallback(self):
        self.login()
        state = {"phase": "pronunciation", "question": 1, "total": 2, "prompt": "яблоко"}
        # Voice is off here: the automatic skip is rate limited too, so the button must be shown.
        with patch("apps.learning.views.rpc", side_effect=[state, RateLimited(17), "Beginner"]):
            with patch("apps.pronunciation.service.rpc", side_effect=RateLimited(17)):
                response = self.client.get(reverse("check", args=[self.session_id]))
        self.assertContains(response, "Слишком много запросов подряд")
        self.assertContains(response, 'value="unavailable"')
        self.assertIsNone(response.context["pronunciation"]["restore"])
