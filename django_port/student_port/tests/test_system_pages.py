from django.test import SimpleTestCase, override_settings
from django.urls import path

from student_port import urls as app_urls


def fail(request):
    raise RuntimeError("private detail")


urlpatterns = [path("fail/", fail)]
handler500 = app_urls.handler500
urlpatterns += app_urls.urlpatterns


@override_settings(DEBUG=False)
class SystemPagesTests(SimpleTestCase):
    def test_unknown_url(self):
        response = self.client.get("/missing/?secret=private")
        self.assertContains(response, "Страница не найдена", status_code=404)
        self.assertNotContains(response, "private", status_code=404)

    @override_settings(ROOT_URLCONF=__name__)
    def test_server_error(self):
        self.client.raise_request_exception = False
        response = self.client.get("/fail/")
        self.assertContains(response, "Ошибка сервера", status_code=500)
        self.assertNotContains(response, "private detail", status_code=500)

    def test_expired_form(self):
        response = self.client_class(enforce_csrf_checks=True).post("/login/")
        self.assertContains(response, "Обновите страницу", status_code=403)
