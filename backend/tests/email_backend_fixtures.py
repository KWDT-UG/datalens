"""Importable backend fixture proving validation never instantiates transports."""

from django.core.mail.backends.base import BaseEmailBackend


class CustomBackend(BaseEmailBackend):
    def __init__(self, *args, **kwargs):
        raise AssertionError("Settings validation must not instantiate a transport.")

    def send_messages(self, email_messages):
        raise AssertionError("Settings validation must not contact a transport.")
