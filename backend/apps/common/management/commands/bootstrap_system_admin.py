"""Create the first application administrator through an explicit operator action."""

import getpass

from django.contrib.auth import get_user_model, password_validation
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.common.models import UserRole
from apps.common.permissions import assign_role, user_role_names


class Command(BaseCommand):
    help = "Create the first DataLens system administrator interactively."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--email", required=True)

    def handle(self, *args, **options):
        user_model = get_user_model()
        username = options["username"]
        email = options["email"]
        if not username or not email:
            raise CommandError("Username and email are required.")
        try:
            with transaction.atomic():
                users = list(user_model._default_manager.select_for_update().all())
                existing = next(
                    (user for user in users if user.username == username), None
                )
                administrators = [
                    user
                    for user in users
                    if user.is_active
                    and UserRole.SYSTEM_ADMINISTRATOR in user_role_names(user)
                ]
                if (
                    existing
                    and existing.is_active
                    and UserRole.SYSTEM_ADMINISTRATOR in user_role_names(existing)
                ):
                    self.stdout.write(
                        "System administrator already exists; credentials preserved."
                    )
                    return
                if existing:
                    raise CommandError(
                        "Username belongs to an existing account; resolve it manually."
                    )
                if administrators:
                    raise CommandError("An active system administrator already exists.")
                password = getpass.getpass("Password: ")
                if password != getpass.getpass("Password (again): "):
                    raise CommandError("Passwords do not match.")
                candidate = user_model(username=username, email=email)
                password_validation.validate_password(password, candidate)
                candidate.set_password(password)
                candidate.is_active = True
                candidate.save()
                assign_role(candidate, UserRole.SYSTEM_ADMINISTRATOR)
        except CommandError:
            raise
        except Exception as error:
            raise CommandError(
                "Administrator bootstrap failed; no account was created."
            ) from error
        self.stdout.write(self.style.SUCCESS("System administrator created."))
