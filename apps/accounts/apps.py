from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "apps.accounts"
    # Keep the original migration graph, content types and account table.
    label = "student_port"

    def ready(self):
        from apps.accounts import auth_sessions  # noqa: F401
