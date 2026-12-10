"""Skeptical checks of the pronunciation step against the Next.js source.

Reference: src/app/api/sessions/pronunciation/route.ts and src/server/pronunciation*.ts.
The provider here is the mock (PRONUNCIATION_PROVIDER="mock", DEBUG=True) via
override_settings; the signing secret (>= 32 chars) is supplied per test. The SQL RPC
layer (student_port.api.rpc) is mocked the same way test_pronunciation.py does, so these
tests exercise the Django API layer and its divergence from the reference route.

Each test names the source location it is checking against.
"""

import hmac
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection
from django.http import Http404
from django.test import TestCase, override_settings

from student_port import pronunciation
from student_port.api import RATE_LIMITED_MESSAGE
from student_port.legacy import RateLimited
from student_port.models import Account

SIGNING_SECRET = "0123456789abcdef" * 4  # 64 chars, >= 32


@override_settings(PRONUNCIATION_PROVIDER="unconfigured", PRONUNCIATION_SIGNING_SECRET="")
class SkepticPronunciationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = uuid4().hex
        cls.student = Account(
            id=uuid4(),
            username="skeptic-pronunciation@example.test",
            email="skeptic-pronunciation@example.test",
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

    # ------------------------------------------------------------------ #
    # Findings: the Django port diverges from route.ts. Tests below fail. #
    # ------------------------------------------------------------------ #

    def test_oversized_audio_is_413_deliberate_deviation(self):
        # route.ts line 85-87: audioFile.size > maxAudioBytes -> 400 "invalid_audio".
        # Django deliberately answers 413 (Payload Too Large) and pronunciation.js shows a
        # "recording too long" message; decided at stage 5 review, kept as a skeptic finding.
        self.login()
        with patch("student_port.api.rpc") as rpc:
            response = self.post(audio=self.audio(pronunciation.MAX_AUDIO_BYTES + 1))
        rpc.assert_not_called()
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json(), {"error": "invalid_audio"})

    def test_unconfigured_provider_records_unavailable_deliberate_deviation(self):
        # route.ts lines 89-95: whenever audio is submitted without an unavailable_reason,
        # the route fetches the expected word, which requires the signing secret; a missing
        # secret returns 503 "pronunciation_signing_not_configured" *before* the provider is
        # consulted. The Django port short-circuits when the provider is unconfigured and
        # records "unavailable" with a 200 instead.
        self.login()
        with patch(
            "student_port.api.rpc", side_effect=[{"attempts_used": 0}, self.result],
        ) as rpc:
            response = self.post(audio=self.audio())
        # Deliberate deviation (stage 5 decision): SPEC says a technical failure must not block
        # the daily assignment, so Django records "unavailable" instead of failing with 503.
        self.assertEqual(response.status_code, 200)
        self.assertEqual(rpc.call_count, 2)

    # -------------------------------------------------------------- #
    # Verified works: behavior that matches the reference (and SPEC). #
    # -------------------------------------------------------------- #

    def test_anonymous_is_401(self):
        # route.ts line 22-24: no account -> 401 "unauthorized".
        response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "unauthorized"})

    def test_invalid_payload_variants_are_400(self):
        # route.ts lines 49-57: bad kind/id/round/question/attempt_key -> 400 "invalid_payload".
        self.login()
        cases = [
            {"session_kind": "quiz"},
            {"session_id": "not-a-uuid"},
            {"round_number": "-1"},
            {"question": "0"},
            {"attempt_key": "bad"},
        ]
        for fields in cases:
            with self.subTest(**fields):
                with patch("student_port.api.rpc") as rpc:
                    response = self.post(**fields)
                rpc.assert_not_called()
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json(), {"error": "invalid_payload"})

    def test_empty_and_non_file_audio_are_400(self):
        # route.ts line 85-87: missing/empty/non-File audio -> 400 "invalid_audio".
        self.login()
        with patch("student_port.api.rpc", return_value={"attempts_used": 0}):
            empty = self.post(audio=self.audio(0))
            text_field = self.post(audio="not-a-file")
        self.assertEqual(empty.status_code, 400)
        self.assertEqual(empty.json(), {"error": "invalid_audio"})
        self.assertEqual(text_field.status_code, 400)
        self.assertEqual(text_field.json(), {"error": "invalid_audio"})

    def test_unavailable_reason_skips_word_fetch_and_signature(self):
        # route.ts lines 75-84: a client-reported reason records "unavailable" with
        # provider "client"/"none", no signature, and never fetches the expected word.
        self.login()
        with patch(
            "student_port.api.rpc", side_effect=[{"attempts_used": 0}, self.result],
        ) as rpc:
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.result)
        self.assertEqual(rpc.await_count, 2)
        context_call, record_call = rpc.await_args_list
        self.assertEqual(context_call.args[1], "pronunciation_question_context")
        self.assertEqual(record_call.args[1], "record_pronunciation_attempt")
        recorded = record_call.kwargs
        self.assertEqual(recorded["status"], "unavailable")
        self.assertEqual(recorded["provider"], "client")
        self.assertEqual(recorded["model_version"], "none")
        self.assertIsNone(recorded["signature"])
        self.assertIsNone(recorded["issued_at"])

    def test_mock_correct_attempt_signs_with_three_decimal_confidence(self):
        # route.ts + pronunciation-canonical.ts: a mock "correct" outcome is signed with
        # confidence "0.920" and the expected word never appears in the JSON response.
        self.login()
        secret = SIGNING_SECRET
        result = dict(self.result, finalized=True, final_status="correct")
        with override_settings(
            DEBUG=True, PRONUNCIATION_PROVIDER="mock", PRONUNCIATION_SIGNING_SECRET=secret,
        ):
            with patch(
                "student_port.api.rpc", side_effect=[{"attempts_used": 0}, "apple", result],
            ) as rpc:
                response = self.post(audio=self.audio())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), result)
        self.assertNotContains(response, "apple")
        word_call, attempt_call = rpc.await_args_list[1:]
        self.assertEqual(word_call.args[1], "pronunciation_expected_word")
        self.assertEqual(attempt_call.args[1], "record_pronunciation_attempt")
        attempt = attempt_call.kwargs
        self.assertEqual(attempt["status"], "correct")
        self.assertEqual(attempt["confidence"], Decimal("0.920"))
        # Canonical payload mirrored from src/server/pronunciation-canonical.ts.
        payload = "\n".join((
            "pronunciation-attempt-v1",
            str(self.student.pk),
            "check",
            str(self.session_id),
            "0", "1", "1",
            "correct",
            "0.920",
            b"mock".hex(),
            b"mock-v1".hex(),
            b"".hex(),
            str(attempt["issued_at"]),
        ))
        expected = hmac.new(secret.encode(), payload.encode(), "sha256").hexdigest()
        self.assertTrue(hmac.compare_digest(attempt["signature"], expected))

    def test_mock_is_refused_when_debug_is_false(self):
        # route.ts pronunciation.ts line 75-77: the mock is refused outside development,
        # so mock_hint="issue" must NOT produce a server "issue"/"correct".
        self.login()
        with override_settings(DEBUG=False, PRONUNCIATION_PROVIDER="mock", PRONUNCIATION_SIGNING_SECRET=SIGNING_SECRET):
            with patch(
                "student_port.api.rpc", side_effect=[{"attempts_used": 0}, self.result],
            ) as rpc:
                response = self.post(audio=self.audio(), mock_hint="issue")
        self.assertEqual(response.status_code, 200)
        recorded = rpc.await_args_list[1].kwargs
        self.assertEqual(recorded["status"], "unavailable")
        self.assertEqual(recorded["provider"], "unconfigured")

    def test_foreign_session_is_403(self):
        # route.ts line 68: the context RPC raises 42501 (RLS) -> 403 "forbidden".
        self.login()
        with patch("student_port.api.rpc", side_effect=Http404()):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"error": "forbidden"})

    def test_signature_rejection_is_409(self):
        # route.ts lines 108-110 and 174-176: a rejected signature -> 409.
        self.login()
        error = Http404()
        cause = RuntimeError()
        cause.diag = type("Diag", (), {"message_primary": "pronunciation_signature_invalid"})()
        error.__cause__ = cause
        with patch("student_port.api.rpc", side_effect=error):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": "pronunciation_signature_rejected"})

    def test_rate_limited_is_429_with_retry_after(self):
        # route.ts rate-limit.ts: P0429 -> 429 with Retry-After and the shared message.
        self.login()
        with patch("student_port.api.rpc", side_effect=RateLimited(17)):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "17")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(
            response.json(),
            {"error": "rate_limited", "message": RATE_LIMITED_MESSAGE},
        )

    def test_recording_failure_is_500_json_not_a_crash(self):
        # route.ts line 179: a generic recording error -> 500 "recording_failed".
        self.login()
        with patch(
            "student_port.api.rpc", side_effect=[{"attempts_used": 0}, DatabaseError("boom")],
        ):
            response = self.post(unavailable_reason="no_mic")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"error": "recording_failed"})
