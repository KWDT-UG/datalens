"""Record admin form denials without changing Django's login policy."""

import logging

from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from .logging import log_event


class LoggedAdminAuthenticationForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        try:
            super().confirm_login_allowed(user)
        except ValidationError:
            # Authentication succeeded; the admin's account policy denied access.
            # Never copy the form error or account details into operational logs.
            log_event("auth.authorization.denied", level=logging.WARNING)
            raise
