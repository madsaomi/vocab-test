from datetime import timedelta

from django.db import connection
from django.test import Client
from django.urls import reverse

from apps.learning.views import MONTHS_GEN_RU
from apps.managers.views import MONTHS as MANAGER_MONTHS
from . import test_skeptic_redesign as fixture


class DeadlineJourneyTests(fixture.SkepticBase):
    def setUp(self):
        self.pupil = self.s_check
        self.assignment = self.assignment_of(self.pupil)
        self.check = reverse("check", args=[self.assignment])
        self.followup = reverse("followup", args=[self.assignment])
        self.group = reverse("teacher_group", args=[self.ga])
        self.report = reverse("teacher_student", args=[self.ga,self.pupil.pk])
        self.login(self.pupil)
        self.teacher_client = Client()
        self.teacher_client.force_login(self.teacher)

    def teacher_assignment(self):
        page=self.teacher_client.get(self.report)
        self.assertEqual(page.status_code,200)
        return next(row for row in page.context["assignments"] if str(row["id"])==str(self.assignment))

    def roster(self):
        page=self.teacher_client.get(self.group)
        self.assertEqual(page.status_code,200)
        return next(row for row in page.context["students"] if str(row["id"])==str(self.pupil.pk))

    def deadline(self, date_back=0):
        with connection.cursor() as c:
            if date_back:
                c.execute("""update public.assignments set assigned_on=%s::date-%s::int,
                    deadline_at=(%s::date-%s::int+1)::timestamp at time zone 'Asia/Tashkent'
                    where id=%s""",[self.today,date_back,self.today,date_back,self.assignment])
            c.execute("""select assigned_on,deadline_at at time zone 'Asia/Tashkent'
                from public.assignments where id=%s""",[self.assignment])
            return c.fetchone()

    def test_today_shows_the_actual_local_deadline_date_for_open_and_missed_assignment(self):
        for date_back in (0,2):
            with self.subTest(date_back=date_back):
                assigned,deadline=self.deadline(date_back)
                self.assertEqual(deadline.date(),assigned+timedelta(days=1))
                self.assertEqual((deadline.hour,deadline.minute),(0,0))
                pupil_page=self.client.get(reverse("today"))
                main=pupil_page.context["main_task"]
                self.assertEqual(main["kind"],"debt" if date_back else "lesson")
                if date_back:
                    self.assertContains(pupil_page,"Просрочено")
                expected=f"до конца дня {assigned.day} {MONTHS_GEN_RU[assigned.month]} {assigned.year} г."
                self.assertContains(pupil_page,expected)

    def test_staff_see_the_last_accepted_day_and_exact_other_times(self):
        assigned,_=self.deadline()
        month=MANAGER_MONTHS[assigned.month-1]
        manager=Client()
        manager.force_login(self.manager)
        with connection.cursor() as c:
            c.execute("insert into public.manager_students (manager_id, student_id) values (%s, %s)",
                [self.manager.pk, self.pupil.pk])
        self.assertEqual(self.teacher_assignment()["deadline_label"],f"до конца дня {assigned:%d.%m.%Y}")
        self.assertContains(manager.get(reverse("manager")+"?show=all"),
            f"до конца дня {assigned.day} {month} {assigned.year} г.")
        with connection.cursor() as c:
            c.execute("update public.assignments set deadline_at=deadline_at-interval '30 minutes' where id=%s",
                [self.assignment])
        self.assertEqual(self.teacher_assignment()["deadline_label"],f"{assigned:%d.%m.%Y}, 23:30")
        self.assertContains(manager.get(reverse("manager")+"?show=all"),
            f"{assigned.day} {month} {assigned.year} г., 23:30")

    def test_teacher_exact_offset_boundary_and_completed_late_total(self):
        outsider=Client()
        outsider.force_login(self.teacher0)
        self.assertEqual(outsider.get(self.group).status_code,404)
        self.assertEqual(outsider.get(self.report).status_code,404)
        for usec,open_status,late in ((1,"open",0),(0,"overdue",1),(-1,"overdue",1)):
            with self.subTest(offset_us=usec):
                with connection.cursor() as c:
                    c.execute("""update public.assignments set completed_at=null,
                        deadline_at=now()+%s * interval '1 microsecond' where id=%s""",[usec,self.assignment])
                self.assertEqual(self.teacher_assignment()["status"],open_status)
                self.assertEqual(self.roster()["overdue"],int(open_status=="overdue"))
                with connection.cursor() as c:
                    c.execute("update public.assignments set completed_at=now() where id=%s",[self.assignment])
                row=self.teacher_assignment()
                self.assertEqual(row["status"],"completed")
                self.assertTrue(row["completed_at"])
                self.assertEqual(self.roster()["overdue"],0)
                self.assertEqual(self.roster()["late"],late)

    def test_open_check_then_late_correction_and_confirmed_retake(self):
        self.assertEqual(self.client.post(self.check,{"step":"start","question":0}).status_code,302)
        self.assertEqual(self.client.get(self.check).context["phase"],"question")
        self.deadline(2)
        continued=self.client.get(reverse("today"))
        self.assertContains(continued,"Просрочено")
        self.assertEqual(continued.context["main_task"]["kind"],"check")
        self.assertEqual(self.teacher_assignment()["status"],"overdue")
        driver=fixture.StudentSessionFlowTests.drive
        _,failed=driver(self,self.check,["wrong","wrong","wrong"]+["right"]*7)
        self.assertFalse(failed.context["state"]["passed"])
        self.assertEqual(self.teacher_assignment()["status"],"overdue")
        follow=self.client.get(self.followup)
        self.client.post(self.followup,{"step":"start_correction","round_number":follow.context["round_number"],"question":0})
        _,finished=driver(self,self.followup,["right"]*20,round_number=True)
        self.assertTrue(finished.context["state"]["passed"])
        self.assertEqual(finished.context["state"]["first_correct"],7)
        self.assertEqual(finished.context["state"]["correct"],10)
        self.assertEqual(self.teacher_assignment()["status"],"completed")
        self.assertEqual(self.roster()["late"],1)
        with connection.cursor() as c:
            c.execute("select completed_at>=deadline_at from public.assignments where id=%s",[self.assignment])
            self.assertTrue(c.fetchone()[0])
        today=self.client.get(reverse("today"))
        self.assertNotContains(today,self.followup)
