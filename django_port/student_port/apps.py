from django.apps import AppConfig


class StudentPortConfig(AppConfig):
    name = "student_port"

    def ready(self):
        from . import auth_sessions  # noqa: F401
