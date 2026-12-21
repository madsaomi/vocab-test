"""Password change page (/password/), a Django port of src/app/password/page.tsx.

The password is stored on the Django Account model only; auth.users.encrypted_password
is left untouched. After a change every auth.sessions row except the current one
(request.session["auth_session_id"]) is deleted, so the other devices are signed out
while the current session stays live.
"""
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.validators import MaxLengthValidator
from django.db import connection, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.core.validation import PASSWORD_MAX

# The reference page requires at least 12 characters (src/app/password/page.tsx).
MIN_PASSWORD_LENGTH = 12


class AccountPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("new_password1", "new_password2"):
            self.fields[name].widget.attrs["minlength"] = str(MIN_PASSWORD_LENGTH)
        for name in ("old_password", "new_password1", "new_password2"):
            # Rejected while cleaning the field, i.e. before any password hashing.
            self.fields[name].validators.append(MaxLengthValidator(PASSWORD_MAX))
            self.fields[name].strip = True  # the sign-in form strips too
            self.fields[name].widget.attrs["maxlength"] = str(PASSWORD_MAX)


@login_required
@require_http_methods(["GET", "POST"])
def password(request):
    form = AccountPasswordChangeForm(user=request.user, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # vocab_app may update only password and last_login (sql/provision/app_role_grants.sql).
            user = form.save(commit=False)
            user.save(update_fields=["password"])
            update_session_auth_hash(request, user)
            current_session_id = request.session.get("auth_session_id")
            with connection.cursor() as cursor:
                if current_session_id is not None:
                    cursor.execute(
                        "delete from auth.sessions where user_id = %s and id <> %s",
                        [user.pk, current_session_id],
                    )
                else:
                    cursor.execute(
                        "delete from auth.sessions where user_id = %s",
                        [user.pk],
                    )
        return redirect(reverse("today"))

    return render(request, "password.html", {
        "form": form,
        "student": request.user,
        "display_name": request.user.display_name or request.user.username,
    })
