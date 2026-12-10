"""Параллельная отправка ответов через HTTP на PostgreSQL.

Пакет содержит тесты ученического сценария и параллельной отправки.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection
from django.test import Client, TransactionTestCase

from student_port.models import Answer

from .test_student_flow import assignment_url, make_assignment, make_items, make_student


class ConcurrentAnswerTests(TransactionTestCase):
    def test_parallel_posts_create_one_answer_and_preserve_the_winning_attempt(self):
        student = make_student("concurrent")
        work = make_assignment(student)
        item, next_item = make_items(work, 2)
        url = assignment_url(work)
        start = Barrier(2, timeout=10)
        endpoints = []
        for submitted in ("  APPLE  ", "  PEAR  "):
            client = Client()
            client.force_login(student)
            endpoints.append((client, submitted))

        def submit(client, raw):
            try:
                start.wait()
                response = client.post(url, {"item": item.pk, "answer": raw})
                return response.status_code, response.headers.get("Location")
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(submit, client, raw) for client, raw in endpoints
            ]
            results = [future.result() for future in futures]

        self.assertEqual(results, [(302, url), (302, url)])
        answers = Answer.objects.filter(item__assignment=work)
        self.assertEqual(answers.count(), 1)
        saved = answers.get(item=item)
        self.assertIn(
            (saved.raw, saved.normalized, saved.verdict, saved.reason),
            [
                ("  APPLE  ", "apple", "correct", "exact"),
                ("  PEAR  ", "pear", "incorrect", "unrecognized_answer"),
            ],
        )
        refreshed = endpoints[0][0].get(url)
        self.assertContains(refreshed, "Вопрос 2 из 2")
        self.assertContains(refreshed, next_item.prompt)
