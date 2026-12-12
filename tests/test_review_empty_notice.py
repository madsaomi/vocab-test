from django.urls import reverse

from .test_skeptic_redesign import SkepticBase


class ReviewEmptyNoticeTests(SkepticBase):
    def test_start_with_nothing_to_review_explains_why(self):
        # s_none has no due words: starting a review must not fail silently.
        self.login(self.s_none)
        resp = self.client.post(reverse("review"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("notice=review_empty", resp["Location"])
        page = self.client.get(resp["Location"].split("#")[0])
        self.assertContains(page, "Сейчас повторять нечего")

    def test_notice_absent_by_default(self):
        self.login(self.s_review)
        self.assertNotContains(self.client.get(reverse("today")), "Сейчас повторять нечего")
