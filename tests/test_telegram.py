import json
import urllib.error
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.notifications import digest as notifications
from apps.notifications.telegram import (
    BAD_CODE_TEXT,
    EXPIRED_CODE_TEXT,
    HELP_TEXT,
    LINKED_TEXT,
)

WEBHOOK_SECRET = "test-webhook-secret"
CRON_SECRET = "test-cron-secret"


@override_settings(TELEGRAM_WEBHOOK_SECRET=WEBHOOK_SECRET)
class WebhookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student_id = uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                [cls.student_id, "tg-webhook-student@example.test"],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                [cls.student_id, "Ученик"],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student')",
                [cls.student_id],
            )

    def make_link(self, code, *, expired=False):
        guardian_id = uuid4()
        expiry = "now() - interval '1 hour'" if expired else "now() + interval '72 hours'"
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.guardians (id, display_name) values (%s, %s)",
                [guardian_id, "Родитель"],
            )
            cursor.execute(
                "insert into public.guardian_links "
                "(guardian_id, student_id, link_code, link_code_expires_at) "
                f"values (%s, %s, %s, {expiry})",
                [guardian_id, self.student_id, code],
            )
        return guardian_id

    def post(self, payload, *, secret=WEBHOOK_SECRET, raw_body=None):
        headers = {}
        if secret is not None:
            headers["HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"] = secret
        body = raw_body if raw_body is not None else json.dumps(payload)
        return self.client.post(
            reverse("telegram_webhook"),
            data=body,
            content_type="application/json",
            **headers,
        )

    def test_wrong_or_missing_secret_is_unauthorized(self):
        for secret in (None, "wrong-secret"):
            with self.subTest(secret=secret):
                response = self.post({"message": {}}, secret=secret)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"error": "unauthorized"})

    @override_settings(TELEGRAM_WEBHOOK_SECRET="")
    def test_unconfigured_secret_is_503(self):
        response = self.post({"message": {}})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"error": "webhook_not_configured"})

    def test_invalid_json_is_rejected(self):
        response = self.post({}, raw_body="{not-json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "invalid_json"})

    def test_non_message_update_is_ignored(self):
        response = self.post({"callback_query": {"id": "1"}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "ignored": True})

    def test_group_chat_is_rejected(self):
        response = self.post({
            "message": {"chat": {"id": -100123456, "type": "supergroup"}, "text": "/start ABC123456789"},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "rejected": "group_chat_forbidden"})

    def test_bare_start_returns_help(self):
        response = self.post({
            "message": {"chat": {"id": 770001, "type": "private"}, "text": "/start"},
        })
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["method"], "sendMessage")
        self.assertEqual(body["chat_id"], 770001)
        self.assertEqual(body["text"], HELP_TEXT)

    def test_start_with_valid_code_links_guardian(self):
        code = "ABC123456789"
        chat_id = 8899001122
        guardian_id = self.make_link(code)
        response = self.post({
            "message": {"chat": {"id": chat_id, "type": "private"}, "text": f"/start {code}"},
        })
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["method"], "sendMessage")
        self.assertEqual(body["chat_id"], chat_id)
        self.assertEqual(body["text"], LINKED_TEXT)

        with connection.cursor() as cursor:
            cursor.execute(
                "select telegram_chat_id from public.guardians where id = %s",
                [guardian_id],
            )
            self.assertEqual(cursor.fetchone()[0], chat_id)
            cursor.execute(
                "select linked_at, link_code from public.guardian_links where guardian_id = %s",
                [guardian_id],
            )
            linked_at, link_code = cursor.fetchone()
            self.assertIsNotNone(linked_at)
            self.assertIsNone(link_code)

    def test_start_with_foreign_code_is_rejected(self):
        self.make_link("ABC123456789")
        response = self.post({
            "message": {"chat": {"id": 8899001122, "type": "private"}, "text": "/start DEF999999999"},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], EXPIRED_CODE_TEXT)

    def test_start_with_expired_code_is_rejected(self):
        self.make_link("ABC123456789", expired=True)
        response = self.post({
            "message": {"chat": {"id": 8899001122, "type": "private"}, "text": "/start ABC123456789"},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], EXPIRED_CODE_TEXT)

    def test_reused_code_is_rejected(self):
        code = "ABC123456789"
        chat_id = 8899001122
        self.make_link(code)
        payload = {"message": {"chat": {"id": chat_id, "type": "private"}, "text": f"/start {code}"}}
        self.assertEqual(self.post(payload).json()["text"], LINKED_TEXT)
        self.assertEqual(self.post(payload).json()["text"], EXPIRED_CODE_TEXT)

    def test_wrong_shaped_code_gets_a_hint(self):
        response = self.post({
            "message": {"chat": {"id": 8899001122, "type": "private"}, "text": "/start ABC-123"},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], BAD_CODE_TEXT)


class CodeHintTextTests(TestCase):
    def test_hints_describe_hex_codes_and_show_no_valid_example(self):
        self.assertIn("12 символов: цифры и буквы A–F", BAD_CODE_TEXT)
        self.assertNotIn("латинских", BAD_CODE_TEXT)
        self.assertIn("/start КОД", HELP_TEXT)
        for text in (HELP_TEXT, BAD_CODE_TEXT):
            self.assertNotRegex(text, r"\b[0-9A-F]{12}\b")


class DigestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.guardian_id = uuid4()
        cls.student_id = uuid4()
        cls.chat_id = 123456789
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.guardians (id, display_name, telegram_chat_id) "
                "values (%s, %s, %s)",
                [cls.guardian_id, "Родитель", cls.chat_id],
            )
            cursor.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                [cls.student_id, "tg-digest-student@example.test"],
            )
            cursor.execute(
                "insert into public.profiles (id, display_name, active) values (%s, %s, true)",
                [cls.student_id, "Ученик"],
            )
            cursor.execute(
                "insert into public.user_roles (user_id, role) values (%s, 'student')",
                [cls.student_id],
            )
            cursor.execute(
                "insert into public.guardian_links (guardian_id, student_id, linked_at) "
                "values (%s, %s, now())",
                [cls.guardian_id, cls.student_id],
            )
            cursor.execute(
                "insert into public.groups (name, level, starts_on) "
                "values (%s, 'Beginner', current_date - 3) returning id",
                ["Digest group"],
            )
            cls.group_id = cursor.fetchone()[0]
            cursor.execute(
                "insert into public.enrollments (group_id, student_id) values (%s, %s)",
                [cls.group_id, cls.student_id],
            )
            cursor.execute(
                "insert into public.assignments "
                "(student_id, group_id, assigned_on, study_day, deadline_at) "
                "values (%s, %s, (now() at time zone 'Asia/Tashkent')::date - 1, 1, "
                "now() - interval '1 hour')",
                [cls.student_id, cls.group_id],
            )
            # Make claim_due_telegram_notifications time-independent (as in parent-notifications.sql).
            cursor.execute(
                "update public.notification_settings set send_hour = 0, send_minute = 0 "
                "where singleton",
            )

    def notification_rows(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "select status, message_text, attempt_count, next_attempt_at "
                "from public.notifications where guardian_id = %s order by created_at",
                [self.guardian_id],
            )
            return cursor.fetchall()

    @override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="", TELEGRAM_BOT_TOKEN="")
    def test_disabled_sends_nothing(self):
        with patch("apps.notifications.digest.send_telegram_notification") as send:
            self.assertIsNone(notifications.run_telegram_digest())
        send.assert_not_called()
        self.assertEqual(self.notification_rows(), [])

    @override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="bot-token")
    def test_enabled_sends_one_report_and_rerun_does_not_duplicate(self):
        with patch(
            "apps.notifications.digest.send_telegram_notification",
            return_value=notifications.DeliveryResult(notifications.SENT),
        ) as send:
            self.assertEqual(notifications.run_telegram_digest(), (1, 0, 0))
            self.assertEqual(notifications.run_telegram_digest(), (0, 0, 0))

        self.assertEqual(send.call_count, 1)
        args = send.call_args[0]
        self.assertEqual(args[0], self.chat_id)
        self.assertIn("Stanford", args[1])
        self.assertIn("Ученик", args[1])

        rows = self.notification_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "sent")
        self.assertEqual(rows[0][2], 1)  # attempt_count

    @override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="bot-token")
    def test_telegram_api_error_does_not_lose_notification(self):
        with patch(
            "apps.notifications.digest.send_telegram_notification",
            return_value=notifications.DeliveryResult(
                notifications.FAILED_RETRYABLE, None, "http_429",
            ),
        ):
            self.assertEqual(notifications.run_telegram_digest(), (1, 0, 0))

        rows = self.notification_rows()
        self.assertEqual(len(rows), 1)
        status, text, attempt_count, next_attempt_at = rows[0]
        self.assertEqual(status, "failed_retryable")
        self.assertEqual(attempt_count, 1)
        self.assertIsNotNone(next_attempt_at)

        with connection.cursor() as cursor:
            cursor.execute(
                "select status, error_message from public.delivery_attempts "
                "where notification_id = (select id from public.notifications where guardian_id = %s)",
                [self.guardian_id],
            )
            attempt_status, error_message = cursor.fetchone()
        self.assertEqual(attempt_status, "failed_retryable")
        self.assertEqual(error_message, "http_429")

    @override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="", TELEGRAM_BOT_TOKEN="")
    def test_management_command_disabled_is_dry_run(self):
        with patch("apps.notifications.digest.send_telegram_notification") as send:
            call_command("send_telegram_digest")
        send.assert_not_called()

    @override_settings(
        TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="bot-token",
    )
    def test_management_command_processes_digest(self):
        with patch(
            "apps.notifications.digest.send_telegram_notification",
            return_value=notifications.DeliveryResult(notifications.SENT),
        ) as send:
            call_command("send_telegram_digest")
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.notification_rows()[0][0], "sent")

    @override_settings(CRON_SECRET=CRON_SECRET, TELEGRAM_NOTIFICATIONS_ENABLED="")
    def test_digest_endpoint_enforces_bearer_secret(self):
        url = reverse("telegram_digest")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(
            self.client.get(url, HTTP_AUTHORIZATION="Bearer wrong-secret").status_code, 401,
        )
        response = self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {CRON_SECRET}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"processed": 0, "dry_run": True})

    @override_settings(CRON_SECRET="")
    def test_digest_endpoint_requires_configuration(self):
        response = self.client.get(reverse("telegram_digest"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"error": "digest_job_not_configured"})


@override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="true", TELEGRAM_BOT_TOKEN="bot-token")
class DeliveryTests(TestCase):
    """send_telegram_notification status mapping (src/server/notifications.ts)."""

    def _http_error(self, status):
        return urllib.error.HTTPError(
            "https://api.telegram.org/botbot-token/sendMessage",
            status,
            "error",
            {},
            None,
        )

    def _ok_response(self, status):
        urlopen = MagicMock()
        urlopen.return_value.__enter__.return_value.status = status
        return urlopen

    def test_invalid_chat_id_is_permanent_group_chat_forbidden(self):
        result = notifications.send_telegram_notification(0, "text")
        self.assertEqual(result.status, "failed_permanent")
        self.assertEqual(result.error_message, "group_chat_forbidden")

    def test_http_ok_is_sent(self):
        with patch("apps.notifications.digest.urllib.request.urlopen", self._ok_response(200)):
            result = notifications.send_telegram_notification(123, "text")
        self.assertEqual(result.status, "sent")
        self.assertIsNone(result.error_message)

    def test_http_429_is_retryable(self):
        with patch(
            "apps.notifications.digest.urllib.request.urlopen",
            side_effect=self._http_error(429),
        ):
            result = notifications.send_telegram_notification(123, "text")
        self.assertEqual(result.status, "failed_retryable")
        self.assertEqual(result.error_message, "http_429")

    def test_http_500_is_permanent_unknown(self):
        with patch(
            "apps.notifications.digest.urllib.request.urlopen",
            side_effect=self._http_error(500),
        ):
            result = notifications.send_telegram_notification(123, "text")
        self.assertEqual(result.status, "failed_permanent")
        self.assertEqual(result.error_message, "delivery_outcome_unknown")

    def test_http_400_is_permanent(self):
        with patch(
            "apps.notifications.digest.urllib.request.urlopen",
            side_effect=self._http_error(400),
        ):
            result = notifications.send_telegram_notification(123, "text")
        self.assertEqual(result.status, "failed_permanent")
        self.assertEqual(result.error_message, "http_400")

    def test_network_error_is_permanent_unknown(self):
        with patch(
            "apps.notifications.digest.urllib.request.urlopen",
            side_effect=urllib.error.URLError("boom"),
        ):
            result = notifications.send_telegram_notification(123, "text")
        self.assertEqual(result.status, "failed_permanent")
        self.assertEqual(result.error_message, "delivery_outcome_unknown")

    def test_request_uses_json_body_and_disables_previews(self):
        urlopen = self._ok_response(200)
        with patch("apps.notifications.digest.urllib.request.urlopen", urlopen):
            notifications.send_telegram_notification(123, "hello")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.telegram.org/botbot-token/sendMessage")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["chat_id"], 123)
        self.assertEqual(payload["text"], "hello")
        self.assertIs(payload["disable_web_page_preview"], True)

    @override_settings(TELEGRAM_NOTIFICATIONS_ENABLED="false", TELEGRAM_BOT_TOKEN="bot-token")
    def test_disabled_is_dry_run(self):
        with patch("apps.notifications.digest.urllib.request.urlopen") as urlopen:
            result = notifications.send_telegram_notification(123, "text")
        urlopen.assert_not_called()
        self.assertEqual(result.status, "dry_run")
        self.assertEqual(result.provider_response, "dry_run")

