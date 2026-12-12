"""Disposable runtime fixture, used only by opt-in local Gunicorn verification."""

from django.conf import settings
from django.core.wsgi import get_wsgi_application

settings.ROOT_URLCONF = "tests.test_logging"
application = get_wsgi_application()
