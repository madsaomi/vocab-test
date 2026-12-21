from datetime import timedelta
from ipaddress import ip_address, ip_network

from django.conf import settings

from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.core.validators import MaxLengthValidator
from django.db import connection, transaction

from apps.accounts.backends import login_account
from apps.core.validation import PASSWORD_MAX

LOGIN_WINDOW = timedelta(minutes=15)
IP_FAILURES = 200  # a whole school can share one address
USER_FAILURES = 5
LOGIN_BLOCKED_MESSAGE = (
    "Слишком много попыток входа. Подождите 15 минут и попробуйте снова."
)


# https://www.cloudflare.com/ips/ — review on range changes. Unknown
# proxies fall back to the Railway peer rather than trusting user input.
CLOUDFLARE_NETWORKS = tuple(map(ip_network, (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)))
PROXIED_HOSTS = {"vocabulary-stanford.uz", "www.vocabulary-stanford.uz"}


def _address(value):
    if not value or "%" in value:
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def _login_source(meta):
    # Railway may already resolve the visitor on Cloudflare ingress.
    # Never use X-Forwarded-For or infer trust from a header's presence.
    peer = _address(meta.get("HTTP_X_REAL_IP")) if settings.RAILWAY_EDGE else None
    if peer is None:
        return meta.get("REMOTE_ADDR", ""), "peer"
    host = meta.get("HTTP_HOST", "").lower().partition(":")[0].rstrip(".")
    if host in PROXIED_HOSTS:
        visitor = _address(meta.get("HTTP_CF_CONNECTING_IP"))
        if not visitor or not visitor.is_global or visitor.is_multicast:
            return str(peer), "railway"
        if visitor == peer:
            # Diagnostic only. This does not establish proxy identity.
            return str(peer), "railway-cf-match"
        if any(peer in network for network in CLOUDFLARE_NETWORKS):
            return str(visitor), "cloudflare"
    return str(peer), "railway"


def login_ip(meta):
    return _login_source(meta)[0]


class BoundedAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Rejected while cleaning the field, i.e. before authenticate() hashes the password.
        self.fields["password"].validators.append(MaxLengthValidator(PASSWORD_MAX))
        self.fields["password"].strip = True  # a password copied from the PDF or a chat brings a space along


class RateLimitedLoginView(LoginView):
    authentication_form = BoundedAuthenticationForm

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        # Deployment check without echoing or logging any visitor address.
        response["X-Login-IP-Source"] = _login_source(request.META)[1]
        return response

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        username_field = form.fields["username"]
        username = username_field.to_python(request.POST.get("username", "").strip())
        keys = [(f"ip:{login_ip(request.META)}", IP_FAILURES)]
        if username and len(username) <= username_field.max_length and "\x00" not in username:
            login = username.lower()
            alias = login_account(login) if "@" not in login else None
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
