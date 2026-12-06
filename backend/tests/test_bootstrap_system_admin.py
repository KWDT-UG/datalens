from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.common.models import UserRole
from apps.common.permissions import user_role_names


class BootstrapSystemAdminTests(TestCase):
    @patch(
        "getpass.getpass",
        side_effect=["StrongInitialPassword!73", "StrongInitialPassword!73"],
    )
    def test_create_and_repeat_preserves_password(self, prompt):
        call_command("bootstrap_system_admin", "firstadmin", email="first@example.test")
        user = get_user_model().objects.get(username="firstadmin")
        original = user.password
        self.assertTrue(user.check_password("StrongInitialPassword!73"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertIn(UserRole.SYSTEM_ADMINISTRATOR, user_role_names(user))
        call_command("bootstrap_system_admin", "firstadmin", email="first@example.test")
        user.refresh_from_db()
        self.assertEqual(user.password, original)
        self.assertEqual(prompt.call_count, 2)

    @patch(
        "getpass.getpass",
        side_effect=["StrongInitialPassword!73", "StrongInitialPassword!73"],
    )
    def test_existing_ordinary_user_is_not_promoted(self, prompt):
        get_user_model().objects.create_user(username="ordinary", password="password")
        with self.assertRaises(CommandError):
            call_command(
                "bootstrap_system_admin", "ordinary", email="ordinary@example.test"
            )
        self.assertEqual(prompt.call_count, 0)
