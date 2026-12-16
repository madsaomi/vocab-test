from datetime import timedelta
from ipaddress import ip_address

from django.conf import settings

from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.core.validators import MaxLengthValidator
from django.db import connection, transaction

from apps.accounts.backends import student_login_account
from apps.core.validation import PASSWORD_MAX

LOGIN_WINDOW = timedelta(minutes=15)
IP_FAILURES = 200  # a whole school can share one address
USER_FAILURES = 5
LOGIN_BLOCKED_MESSAGE = (
    "Слишком много попыток входа. Подождите 15 минут и попробуйте снова."
)


def login_ip(meta):
    if settings.RAILWAY_EDGE:
        try:
            return str(ip_address(meta.get("HTTP_X_REAL_IP", "")))
        except ValueError:
            pass
    return meta.get("REMOTE_ADDR", "")


class BoundedAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Rejected while cleaning the field, i.e. before authenticate() hashes the password.
        self.fields["password"].validators.append(MaxLengthValidator(PASSWORD_MAX))


class RateLimitedLoginView(LoginView):
    authentication_form = BoundedAuthenticationForm

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        username_field = form.fields["username"]
        username = username_field.to_python(request.POST.get("username", "").strip())
        keys = [(f"ip:{login_ip(request.META)}", IP_FAILURES)]
        if username and len(username) <= username_field.max_length and "\x00" not in username:
            login = username.lower()
            alias = student_login_account(login) if "@" not in login else None
            keys.append((f"user:{alias.username if alias else login}", USER_FAILURES))

        with transaction.atomic(), connection.cursor() as cursor:
            # Take locks in the same order for every request and hold them through
            # authentication and failure registration.
            for key, _ in keys:
                cursor.execute(
                    "select pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0))",
                    [key],
                )

            for key, limit in keys:
                cursor.execute(
                    "select private.login_blocked(%s, %s, %s)",
                    [key, limit, LOGIN_WINDOW],
                )
                if cursor.fetchone()[0]:
                    return self._blocked_response(username)

            if form.is_valid():
                return self.form_valid(form)

            for key, _ in keys:
                cursor.execute("select private.register_login_failure(%s)", [key])
            return self.form_invalid(form)

    def _blocked_response(self, username):
        form_kwargs = self.get_form_kwargs()
        form_kwargs.pop("data", None)
        form_kwargs.pop("files", None)
        form_kwargs["initial"] = {**form_kwargs["initial"], "username": username}
        form = self.get_form_class()(**form_kwargs)
        # An unbound form skips cleaning and has no cleaned_data of its own.
        form.cleaned_data = {}
        form.add_error(None, LOGIN_BLOCKED_MESSAGE)
        response = self.render_to_response(self.get_context_data(form=form), status=429)
        response.headers["Retry-After"] = str(int(LOGIN_WINDOW.total_seconds()))
        return response
