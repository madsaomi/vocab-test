from django.urls import reverse

from .test_staff import StaffPagesTests as Base


class StaffOverviewTests(Base):
    """Overview landing pages: role access, KPI row, sidebar shell. Reuses the staff fixture."""

    def _owner(self):
        from apps.accounts.models import Account
        return Account.objects.get(username="staff-owner@example.test")

    def test_overview_pages_render_with_kpis_and_sidebar(self):
        owner = self._owner()
        for account, name in ((owner, "admin_overview"), (self.manager, "manager_overview"),
                              (self.teacher, "teacher_overview")):
            with self.subTest(page=name):
                self.login(account)
                page = self.client.get(reverse(name))
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, 'class="kpi-row"')
                self.assertContains(page, 'class="sidebar"')
                self.assertContains(page, 'aria-label="Разделы"')
                self.assertNotContains(page, "<style")

    def test_overview_pages_are_role_gated(self):
        owner = self._owner()
        for account, name, allowed in (
            (owner, "admin_overview", True), (self.manager, "admin_overview", False),
            (self.teacher, "admin_overview", False), (self.student, "admin_overview", False),
            (self.manager, "manager_overview", True), (self.teacher, "manager_overview", False),
            (self.student, "manager_overview", False),
            (self.teacher, "teacher_overview", True), (self.manager, "teacher_overview", False),
            (self.student, "teacher_overview", False),
        ):
            with self.subTest(account=account.username, page=name):
                self.login(account)
                status = self.client.get(reverse(name)).status_code
                self.assertEqual(status, 200 if allowed else 404)

    def test_overview_pages_redirect_anonymous_to_login(self):
        for name in ("admin_overview", "manager_overview", "teacher_overview"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])

    def test_student_page_has_no_sidebar(self):
        self.login(self.student)
        page = self.client.get(reverse("today"))
        self.assertNotContains(page, 'class="sidebar"')

    def test_sort_links_and_unknown_sort_do_not_break_tables(self):
        self.login(self.teacher)
        for query in ("?sort=name&dir=asc", "?sort=zzz&dir=up", "?page=999"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(reverse("teacher_group", args=[self.group_id]) + query).status_code, 200)
                self.assertEqual(self.client.get(reverse("teacher_groups") + query).status_code, 200)
        self.login(self.manager)
        for query in ("?sort=debt&dir=desc&all=1", "?sort=zzz", "?page=-3"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(reverse("manager") + query).status_code, 200)
                self.assertEqual(self.client.get(reverse("manager_parents") + query).status_code, 200)

    def test_student_card_has_no_collapsed_details(self):
        self.login(self.teacher)
        page = self.client.get(reverse("teacher_student", args=[self.group_id, self.student.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("<details", page.content.decode().split("<main", 1)[1])
        for heading in ("Календарь заданий", "Проблемные слова", "Ближайшие повторения",
                        "Активность и прерывания", "История попыток"):
            self.assertContains(page, heading)
