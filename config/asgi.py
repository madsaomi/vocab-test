import os

from django.core.asgi import get_asgi_application

from config.capacity import RequestGate, web_capacity

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
# Enable pooling for web workers only. Management commands use direct connections.
os.environ.setdefault("DJANGO_WEB_POOL", "1")
_, limit = web_capacity(os.environ)
application = RequestGate(get_asgi_application(), limit)
