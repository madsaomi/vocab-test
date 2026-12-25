from uuid import uuid4

from django.db import connection
from django.test import Client, TestCase
from django.urls import reverse

from . import test_admin
from .assignment_fixtures import issue_day_one


RU = "\u043a\u043d\u0438\u0433\u0430"
UZ = "kitob"
KAA = "kitap"


class GroupPromptLanguageTests(TestCase):
    def setUp(self):
        class Fixture(test_admin.AdminPagesTests):
            password = uuid4().hex

        with connection.cursor() as cursor:
            create = Fixture._create_account
            self.admin = create(cursor,"lg-owner","Synthetic admin","admin")
            self.teacher = create(cursor,"lg-t","Synthetic teacher","teacher")
            self.manager = create(cursor,"lg-m","Synthetic manager","manager")
            self.pupils = {
                lang: create(cursor,"lg-"+lang,"Synthetic "+lang,"student")
                for lang in ("ru","uz","kaa","fallback","legacy")
            }
            cursor.execute("select (now() at time zone 'Asia/Tashkent')::date")
            self.today = cursor.fetchone()[0]
            self.create_word(cursor, "book", RU, UZ, KAA, 1)
            self.create_word(cursor, "map", "карта", "xarita", "karta", 2)
            self.create_word(cursor, "school", "школа", "maktab", "mektep", 3)
            cursor.execute("update public.profiles set prompt_language='kaa' where id=%s", [self.pupils["uz"].pk])
            self.create_word(cursor, "pen", "\u0440\u0443\u0447\u043a\u0430", "ruchka", None, 2)
        self.groups = reverse("admin_groups")
        self.c = Client(enforce_csrf_checks=True)
        self.c.force_login(self.admin)

    def create_word(self, cursor, word, ru, uz, kaa, day):
        cursor.execute("""insert into public.vocabulary_imports(owner_id,file_hash,rows,committed_at)
            values(%s,%s,'[]',now()) returning id""",[self.admin.pk,uuid4().hex*2])
        batch=cursor.fetchone()[0]
        cursor.execute("insert into public.word_senses(word_key,sense_key) values(%s,'primary') returning id",[word])
        sense=cursor.fetchone()[0]
        cursor.execute("""insert into public.word_versions(sense_id,version,import_id,content,created_at)
            values(%s,1,%s,jsonb_build_object('word',%s::text,'word_key',%s::text,'sense_key','primary',
            'translation',%s::text,'level','Beginner','day',%s::int),now()-interval '1 day') returning id""",
            [sense,batch,word,word,ru,day])
        version=cursor.fetchone()[0]
        for lang,prompt in (("uz",uz),("kaa",kaa)):
            if prompt:
                cursor.execute("insert into public.word_version_translations(word_version_id,language_code,prompt) values(%s,%s,%s)",
                               [version,lang,prompt])

    def save(self, group, tag, lang, mode="create", csrf=True):
        page=self.c.get(self.groups)
        self.assertEqual(page.status_code,200)
        headers={"HTTP_X_CSRFTOKEN":self.c.cookies["csrftoken"].value} if csrf else {}
        return self.c.post(self.groups,{"id":group,"mode":mode,"name":"Synthetic "+tag,
            "level":"Beginner","start":self.today.isoformat(),"teacher":self.teacher.pk,
            "manager":self.manager.pk,"students":[self.pupils[tag].pk],"prompt_language":lang},**headers)

    def learner(self, tag):
        c=Client()
        c.force_login(self.pupils[tag])
        return c

    def assigned(self, tag, day=1):
        with connection.cursor() as cursor:
            cursor.execute("""select a.id,i.prompt_language,a.prompt_language_fallback
                from public.assignments a join public.assignment_items i on i.assignment_id=a.id
                where student_id=%s and study_day=%s""",[self.pupils[tag].pk,day])
            return cursor.fetchone()

    def test_actual_group_form_and_immutable_learner_prompts(self):
        self.assertContains(self.c.get(self.groups),"prompt_language")
        group_ids={}
        for lang in ("ru","uz","kaa"):
            group=group_ids[lang]=uuid4()
            self.assertRedirects(self.save(group,lang,lang),self.groups+"?status=saved")
        with connection.cursor() as cursor:
            issue_day_one(cursor,self.today)
        for lang,prompt in (("ru",RU),("uz",UZ),("kaa",KAA)):
            with self.subTest(lang=lang):
                aid,frozen,fallback=self.assigned(lang)
                self.assertEqual((frozen,fallback),(lang,False))
                c=self.learner(lang)
                self.assertContains(c.get(reverse("study",args=[aid])),prompt)
                url=reverse("check",args=[aid])
                c.post(url,{"step":"start","question":0})
                question=c.get(url)
                self.assertEqual(question.context["state"]["prompt"],prompt)
                self.assertNotIn("expected",question.context["state"])
                if lang=="uz":
                    self.assertRedirects(self.save(group_ids[lang],lang,"kaa","update"),self.groups+"?status=saved")
                    self.assertEqual(c.get(url).context["state"]["prompt"],UZ)
                    self.assertEqual(self.learner("kaa").get(url).status_code,404)
                    with connection.cursor() as cursor:
                        cursor.execute("select private.issue_assignments(%s,%s::date+7)",
                                       [self.pupils[lang].pk,self.today])
                    self.assertEqual(self.assigned(lang,3)[1:],("kaa",False))
                for answer in ("wrong","wrong 2","wrong 3") if lang=="uz" else ("book",):
                    c.post(url,{"step":"write","question":1,"answer":answer})
                self.assertEqual(c.get(url).context["state"]["prompt"],prompt)
                c.post(url,{"step":"unavailable","question":1})
                self.assertEqual(c.get(url).context["state"]["verdict"],"incorrect" if lang=="uz" else "correct")
                c.post(url,{"step":"next","question":1})
                if lang=="uz":
                    follow=reverse("followup",args=[aid])
                    report=c.get(follow).context["state"]
                    self.assertEqual(report["missed"][0]["prompt"],UZ)
                    c.post(follow,{"step":"start_correction","round_number":1,"question":0})
                    self.assertEqual(c.get(follow).context["state"]["prompt"],UZ)
                    c.post(follow,{"step":"correction_write","round_number":1,"question":1,"answer":"book"})
                    c.post(follow,{"step":"correction_next","round_number":1,"question":1})
                    c.post(follow,{"step":"start_retake","round_number":1,"question":0})
                    self.assertEqual(c.get(follow).context["state"]["prompt"],UZ)
                    c.post(follow,{"step":"write","round_number":1,"question":1,"answer":"book"})
                    c.post(follow,{"step":"unavailable","round_number":1,"question":1})
                    c.post(follow,{"step":"next","round_number":1,"question":1})
                    result=c.get(follow).context["state"]
                    self.assertTrue(result["passed"])
                    self.assertEqual(result["first_correct"],0)

    def test_fallback_and_legacy_groups_require_explicit_opt_in(self):
        group,legacy=uuid4(),uuid4()
        self.assertRedirects(self.save(group,"fallback","kaa"),self.groups+"?status=saved")
        self.assertRedirects(self.save(legacy,"legacy",""),self.groups+"?status=saved")
        with connection.cursor() as c:
            c.execute("update public.groups set prompt_language='uz' where id=%s",[legacy])
            # A complete newer version exists, but was published after Day 2's deadline.
            c.execute("""
                insert into public.word_versions(sense_id,version,import_id,content,created_at)
                select sense_id,2,import_id,content,(%s::date+7)::timestamp at time zone 'Asia/Tashkent'
                from public.word_versions where content->>'word'='pen' returning id
            """, [self.today])
            new_pen = c.fetchone()[0]
            c.execute("insert into public.word_version_translations(word_version_id,language_code,prompt) values(%s,'kaa','qálem')",
                      [new_pen])
            c.execute("select private.issue_assignments(null,%s::date+4)",[self.today])
        legacy_form = self.c.get(self.groups, {"edit":legacy})
        self.assertContains(legacy_form, '<option value="" selected>Без изменений: русский</option>', html=True)
        self.assertRedirects(self.save(legacy,"legacy","","update"),self.groups+"?status=saved")
        with connection.cursor() as cursor:
            cursor.execute("select prompt_language,prompt_language_enabled from public.groups where id=%s", [legacy])
            self.assertEqual(cursor.fetchone(), ("uz", False))
        self.assertEqual(self.assigned("legacy")[1:],("ru",False))
        fallback_aid, _, _ = self.assigned("fallback",2)
        self.assertEqual(self.assigned("fallback",2)[1:],("ru",True))
        with connection.cursor() as cursor:
            cursor.execute("""
                select v.content->>'word', i.prompt_language, v.version from public.assignment_items i
                join public.word_versions v on v.id=i.word_version_id where i.assignment_id=%s
                order by i.position
            """, [fallback_aid])
            self.assertEqual(cursor.fetchall(), [("map", "ru", 1), ("pen", "ru", 1)])
            cursor.execute("update public.assignments set assigned_on=%s::date-1 where id=%s",
                           [self.today, fallback_aid])
        study = self.learner("fallback").get(reverse("study",args=[fallback_aid]))
        self.assertContains(study,"не для всех слов готов перевод")
        page=self.c.get(self.groups,{"edit":group})
        self.assertContains(page,'data-prompt-fallback-count="1"')

    def test_invalid_and_unauthorized_group_edit_does_not_write(self):
        group=uuid4()
        self.assertEqual(self.save(group,"ru","not-a-language").status_code,200)
        self.assertEqual(self.save(group,"ru","uz",csrf=False).status_code,403)
        c=Client()
        c.force_login(self.teacher)
        self.assertEqual(c.post(self.groups,{"id":group,"prompt_language":"uz"}).status_code,404)
        with connection.cursor() as cursor:
            cursor.execute("select count(*) from public.groups where id=%s",[group])
            self.assertEqual(cursor.fetchone()[0],0)
