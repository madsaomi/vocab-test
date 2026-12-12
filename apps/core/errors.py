from django.http import HttpResponse
from django.template.loader import render_to_string
from django.views.csrf import csrf_failure as default_csrf_failure


def _page(code, title, detail):
    # Avoid session and database access even when handling a server error.
    html = render_to_string("error.html", {"error_code": code, "title": title, "detail": detail})
    return HttpResponse(html, status=code)


def bad_request(request, exception):
    return _page(400, "Не удалось открыть страницу", "Проверьте адрес или откройте нужный раздел из кабинета.")


def forbidden(request, exception):
    return _page(403, "Доступ ограничен", "У вашего аккаунта нет доступа к этому разделу. Если он нужен для работы, обратитесь к администратору.")


def not_found(request, exception):
    return _page(404, "Страница не найдена", "Возможно, ссылка устарела или в адресе есть ошибка.")


def server_error(request):
    return _page(500, "Ошибка сервера", "Попробуйте открыть кабинет через несколько минут. Перед повторной отправкой проверьте, сохранились ли изменения.")


def csrf_failure(request, reason=""):
    if request.path.startswith("/api/"):
        return default_csrf_failure(request, reason=reason)
    return _page(403, "Обновите страницу", "Не удалось подтвердить отправку формы. Откройте её заново из кабинета и повторите действие.")
