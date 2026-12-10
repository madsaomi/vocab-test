"""Password change page (/password/), a Django port of src/app/password/page.tsx.

The password is stored on the Django Account model only; auth.users.encrypted_password
is left untouched. After a change every auth.sessions row except the current one
(request.session["auth_session_id"]) is deleted, so the other devices are signed out
while the current session stays live.
"""
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.password_validation import MinimumLengthValidator
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

# The reference page requires at least 12 characters (src/app/password/page.tsx).
MIN_PASSWORD_LENGTH = 12


class AccountPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("new_password1", "new_password2"):
            self.fields[name].widget.attrs["minlength"] = str(MIN_PASSWORD_LENGTH)

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("new_password1")
        if password and not self.has_error("new_password2"):
            try:
                MinimumLengthValidator(MIN_PASSWORD_LENGTH).validate(password, self.user)
            except ValidationError as error:
                self.add_error("new_password2", error)
        return cleaned


@login_required
@require_http_methods(["GET", "POST"])
def password(request):
    form = AccountPasswordChangeForm(user=request.user, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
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
