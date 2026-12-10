from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from student_port.models import Answer, Assignment, Item, Student


TEST_PASSWORD = "fictional-student-password-for-tests"


def make_student(username):
    return Student.objects.create_user(
        username=username,
        password=TEST_PASSWORD,
        display_name=f"Ученик {username}",
    )


def make_assignment(student, assigned_on=None, *, group_name="Пилотная группа"):
    if assigned_on is None:
        assigned_on = timezone.localdate()
    return Assignment.objects.create(
        student=student,
        group_name=group_name,
        assigned_on=assigned_on,
        study_day=1,
        deadline_at=datetime.combine(
            assigned_on, time(23, 59), tzinfo=ZoneInfo("Asia/Tashkent")
        ),
    )


def make_items(assignment, count):
    return [
        Item.objects.create(
            assignment=assignment,
            position=position,
            prompt=f"Переведите слово №{position}",
            expected="apple",
            approved_spellings=["aple"],
        )
        for position in range(1, count + 1)
    ]


def assignment_url(assignment):
    return reverse("assignment", kwargs={"assignment_id": assignment.pk})


class StudentFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = make_student("reader")
        cls.other_student = make_student("other")

    def test_login_today_uses_tashkent_date_and_lists_previous_assignments(self):
        tashkent_day = date(2026, 12, 10)
        previous = make_assignment(
            self.student,
            tashkent_day - timedelta(days=1),
            group_name="Вчерашняя группа",
        )
        current = make_assignment(
            self.student, tashkent_day, group_name="Группа нового дня"
        )
        foreign = make_assignment(
            self.other_student, tashkent_day, group_name="Чужая группа"
        )
        today_url = reverse("today")

        with patch(
            "django.utils.timezone.now",
            return_value=datetime(
                2026, 12, 9, 18, 59, 59, tzinfo=datetime_timezone.utc
            ),
        ):
            login = self.client.post(
                reverse("login"),
                {"username": self.student.username, "password": TEST_PASSWORD},
            )
            self.assertRedirects(login, today_url, fetch_redirect_response=False)
            before_midnight = self.client.get(today_url)
            self.assertContains(before_midnight, assignment_url(previous))
            self.assertNotContains(before_midnight, assignment_url(current))
            self.assertNotContains(before_midnight, "Предыдущие задания")

        with patch(
            "django.utils.timezone.now",
            return_value=datetime(
                2026, 12, 9, 19, 0, 0, tzinfo=datetime_timezone.utc
            ),
        ):
            after_midnight = self.client.get(today_url)
            self.assertContains(after_midnight, self.student.display_name)
            self.assertContains(after_midnight, "10 декабря 2026")
            self.assertContains(after_midnight, "Предыдущие задания")
            self.assertContains(after_midnight, assignment_url(current))
            self.assertContains(after_midnight, assignment_url(previous))
            self.assertNotContains(after_midnight, assignment_url(foreign))
            self.assertNotContains(after_midnight, "На сегодня заданий нет")
            page = after_midnight.content.decode(after_midnight.charset)
            self.assertLess(
                page.index(assignment_url(current)), page.index("Предыдущие задания")
            )
            self.assertLess(
                page.index("Предыдущие задания"), page.index(assignment_url(previous))
            )

    def test_today_shows_empty_state_and_keeps_previous_assignments_visible(self):
        previous = make_assignment(
            self.student, timezone.localdate() - timedelta(days=1)
        )
        self.client.force_login(self.student)

        response = self.client.get(reverse("today"))

        self.assertContains(response, "На сегодня заданий нет")
        self.assertContains(response, "Предыдущие задания")
        self.assertContains(response, assignment_url(previous))

    def test_logout_requires_post(self):
        self.client.force_login(self.student)
        logout_url = reverse("logout")
        today_url = reverse("today")
        login_url = reverse("login")

        self.assertEqual(self.client.get(logout_url).status_code, 405)
        self.assertContains(self.client.get(today_url), self.student.display_name)
        self.assertRedirects(self.client.post(logout_url), login_url)
        self.assertRedirects(
            self.client.get(today_url),
            f"{login_url}?next={today_url}",
            fetch_redirect_response=False,
        )

    def test_other_student_cannot_get_or_post_assignment(self):
        work = make_assignment(self.student)
        item, = make_items(work, 1)
        url = assignment_url(work)
        self.client.force_login(self.other_student)

        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(url, {"item": item.pk, "answer": item.expected}).status_code,
            404,
        )
        self.assertFalse(Answer.objects.filter(item__assignment=work).exists())

    def test_login_is_required_for_today_and_assignment(self):
        work = make_assignment(self.student)
        item, = make_items(work, 1)
        url = assignment_url(work)
        login_url = reverse("login")
        today_url = reverse("today")
        requests = [
            (self.client.get(today_url), today_url),
            (self.client.get(url), url),
            (self.client.post(url, {"item": item.pk, "answer": item.expected}), url),
        ]

        for response, target in requests:
            with self.subTest(method=response.wsgi_request.method, target=target):
                self.assertRedirects(
                    response,
                    f"{login_url}?next={target}",
                    fetch_redirect_response=False,
                )
        self.assertFalse(Answer.objects.filter(item__assignment=work).exists())

    def test_answers_are_saved_and_refresh_shows_next_question(self):
        work = make_assignment(self.student)
        items = make_items(work, 5)
        url = assignment_url(work)
        self.client.force_login(self.student)
        # A skip is persisted as an empty answer with the no_answer reason.
        cases = [
            ({"answer": "  APPLE  "}, ("correct", "  APPLE  ", "apple", "exact")),
            (
                {"answer": "  PEAR  "},
                ("incorrect", "  PEAR  ", "pear", "unrecognized_answer"),
            ),
            (
                {"answer": "discard this text", "skip": "1"},
                ("incorrect", "", "", "no_answer"),
            ),
            (
                {"answer": "  APLE  "},
                ("spelling", "  APLE  ", "aple", "approved_one_edit"),
            ),
        ]

        initial = self.client.get(url)
        self.assertContains(initial, "Вопрос 1 из 5")
        self.assertContains(initial, items[0].prompt)

        for index, (fields, expected) in enumerate(cases):
            item = items[index]
            with self.subTest(position=item.position):
                response = self.client.post(url, {"item": item.pk, **fields})
                self.assertRedirects(response, url, fetch_redirect_response=False)
                saved = Answer.objects.get(item=item)
                self.assertEqual(
                    (saved.verdict, saved.raw, saved.normalized, saved.reason),
                    expected,
                )
                refreshed = self.client.get(url)
                self.assertContains(refreshed, f"Вопрос {index + 2} из 5")
                self.assertContains(refreshed, items[index + 1].prompt)

        self.assertEqual(Answer.objects.filter(item__assignment=work).count(), 4)

    def test_duplicate_post_preserves_first_answer_and_progress(self):
        work = make_assignment(self.student)
        item, next_item = make_items(work, 2)
        url = assignment_url(work)
        self.client.force_login(self.student)

        first = self.client.post(url, {"item": item.pk, "answer": "  PEAR  "})
        self.assertRedirects(first, url, fetch_redirect_response=False)
        original = Answer.objects.get(item=item)

        duplicate = self.client.post(url, {"item": item.pk, "answer": item.expected})
        self.assertRedirects(duplicate, url, fetch_redirect_response=False)
        self.assertEqual(Answer.objects.filter(item__assignment=work).count(), 1)
        saved = Answer.objects.get(item=item)
        self.assertEqual(saved.pk, original.pk)
        self.assertEqual(saved.answered_at, original.answered_at)
        self.assertEqual(
            (saved.verdict, saved.raw, saved.normalized, saved.reason),
            ("incorrect", "  PEAR  ", "pear", "unrecognized_answer"),
        )
        refreshed = self.client.get(url)
        self.assertContains(refreshed, "Вопрос 2 из 2")
        self.assertContains(refreshed, next_item.prompt)

    def test_completion_requires_at_least_eighty_percent_including_spelling(self):
        self.client.force_login(self.student)

        for total, correct, should_complete in [
            (10, 8, True),
            (10, 7, False),
            (7, 6, True),
            (7, 5, False),
        ]:
            with self.subTest(total=total, correct=correct):
                work = make_assignment(self.student)
                items = make_items(work, total)
                url = assignment_url(work)

                for item in items:
                    if item.position == 1:
                        submitted = "aple"
                    elif item.position <= correct:
                        submitted = item.expected
                    else:
                        submitted = "pear"
                    response = self.client.post(
                        url, {"item": item.pk, "answer": submitted}
                    )
                    self.assertRedirects(response, url, fetch_redirect_response=False)
                    if item.position == total - 1:
                        work.refresh_from_db()
                        self.assertIsNone(work.completed_at)

                work.refresh_from_db()
                answers = Answer.objects.filter(item__assignment=work)
                self.assertEqual(answers.count(), total)
                self.assertEqual(answers.filter(verdict="correct").count(), correct - 1)
                self.assertEqual(answers.filter(verdict="spelling").count(), 1)
                if should_complete:
                    self.assertIsNotNone(work.completed_at)
                    self.assertContains(self.client.get(url), "Задание выполнено")
                else:
                    self.assertIsNone(work.completed_at)
                    self.assertContains(self.client.get(url), "Порог не набран")
