from django.apps import AppConfig


class CommonConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common"

    def ready(self):
        from django.contrib.auth.signals import user_login_failed

        from .logging import log_authentication_failure

        user_login_failed.connect(
            log_authentication_failure,
            dispatch_uid="datalens.authentication.failure.logging",
        )
