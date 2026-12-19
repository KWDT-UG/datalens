import logging
import os
import re

from django.contrib import admin
from django.db import Error, connection
from django.http import JsonResponse
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.approvals.views import ApprovalRequestViewSet
from apps.common.admin_api import (
    AcceptInvitationView,
    AdminInvitationDetailView,
    AdminInvitationListCreateView,
    AdminInvitationResendView,
    AdminRoleListView,
    AdminUserDetailView,
    AdminUserListCreateView,
)
from apps.common.admin_auth import LoggedAdminAuthenticationForm
from apps.common.auth import (
    CsrfTokenView,
    LoginView,
    LogoutView,
    MeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    PasswordResetTokenValidationView,
)
from apps.common.dashboard import DashboardView
from apps.common.logging import log_event
from apps.common.sync import SyncPullView, SyncPushView
from apps.communities.views import CommunityViewSet
from apps.groups.views import GroupActivityViewSet, GroupViewSet
from apps.impacts.views import ImpactRecordViewSet
from apps.institutions.views import InstitutionViewSet
from apps.members.views import MemberViewSet
from apps.participation.views import (
    CommitteeMembershipViewSet,
    CommitteeViewSet,
    CooperativeMembershipViewSet,
    CooperativeViewSet,
)
from apps.resources.views import (
    ProgramViewSet,
    ResourceBeneficiaryViewSet,
    ResourceCategoryViewSet,
    ResourcePaymentObligationViewSet,
    ResourcePaymentTransactionViewSet,
    ResourceThematicAreaViewSet,
    ResourceViewSet,
    ThematicAreaViewSet,
)


def health_check(_request):
    response = JsonResponse({"status": "ok"})
    version = os.getenv("APP_VERSION", "")
    if os.getenv("DATALENS_ENVIRONMENT") == "staging" and re.fullmatch(
        r"sha-[0-9a-f]{40}", version
    ):
        response["X-Data-Lens-Version"] = version
        response["Cache-Control"] = "no-store"
    return response


def readiness_check(_request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Error as exc:
        log_event("database.connection.failed", level=logging.ERROR, error=exc)
        response = JsonResponse({"status": "unavailable"}, status=503)
    else:
        response = JsonResponse({"status": "ready"})
    response["Cache-Control"] = "no-store"
    return response


router = DefaultRouter()
router.register("communities", CommunityViewSet, basename="community")
router.register("groups", GroupViewSet, basename="group")
router.register("group-activities", GroupActivityViewSet, basename="group-activity")
router.register("members", MemberViewSet, basename="member")
router.register("institutions", InstitutionViewSet, basename="institution")
router.register("committees", CommitteeViewSet, basename="committee")
router.register(
    "committee-memberships",
    CommitteeMembershipViewSet,
    basename="committee-membership",
)
router.register(
    "resource-payment-obligations",
    ResourcePaymentObligationViewSet,
    basename="resource-payment-obligation",
)
router.register(
    "resource-payment-transactions",
    ResourcePaymentTransactionViewSet,
    basename="resource-payment-transaction",
)
router.register("cooperatives", CooperativeViewSet, basename="cooperative")
router.register(
    "cooperative-memberships",
    CooperativeMembershipViewSet,
    basename="cooperative-membership",
)
router.register("thematic-areas", ThematicAreaViewSet, basename="thematic-area")
router.register("programs", ProgramViewSet, basename="program")
router.register(
    "resource-categories",
    ResourceCategoryViewSet,
    basename="resource-category",
)
router.register("resources", ResourceViewSet, basename="resource")
router.register(
    "resource-beneficiaries",
    ResourceBeneficiaryViewSet,
    basename="resource-beneficiary",
)
router.register(
    "resource-thematic-areas",
    ResourceThematicAreaViewSet,
    basename="resource-thematic-area",
)
router.register("impact-records", ImpactRecordViewSet, basename="impact-record")
router.register(
    "approval-requests", ApprovalRequestViewSet, basename="approval-request"
)

admin.site.login_form = LoggedAdminAuthenticationForm

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health_check, name="health-check"),
    path("ready/", readiness_check, name="readiness-check"),
    path("api/v1/auth/login/", LoginView.as_view(), name="auth-login"),
    path("api/v1/auth/csrf/", CsrfTokenView.as_view(), name="auth-csrf"),
    path("api/v1/auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("api/v1/auth/me/", MeView.as_view(), name="auth-me"),
    path(
        "api/v1/auth/password-reset/request/",
        PasswordResetRequestView.as_view(),
        name="auth-password-reset-request",
    ),
    path(
        "api/v1/auth/password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path(
        "api/v1/auth/password-reset/validate/",
        PasswordResetTokenValidationView.as_view(),
        name="auth-password-reset-validate",
    ),
    path("api/v1/dashboard/", DashboardView.as_view(), name="dashboard"),
    path(
        "api/v1/auth/accept-invitation/",
        AcceptInvitationView.as_view(),
        name="accept-invitation",
    ),
    path(
        "api/v1/admin/users/", AdminUserListCreateView.as_view(), name="admin-user-list"
    ),
    path(
        "api/v1/admin/users/<int:user_id>/",
        AdminUserDetailView.as_view(),
        name="admin-user-detail",
    ),
    path("api/v1/admin/roles/", AdminRoleListView.as_view(), name="admin-role-list"),
    path(
        "api/v1/admin/invitations/",
        AdminInvitationListCreateView.as_view(),
        name="admin-invitation-list",
    ),
    path(
        "api/v1/admin/invitations/<int:invitation_id>/",
        AdminInvitationDetailView.as_view(),
        name="admin-invitation-detail",
    ),
    path(
        "api/v1/admin/invitations/<int:invitation_id>/resend/",
        AdminInvitationResendView.as_view(),
        name="admin-invitation-resend",
    ),
    path("api/v1/", include(router.urls)),
    path("api/v1/sync/pull/", SyncPullView.as_view(), name="sync-pull"),
    path("api/v1/sync/push/", SyncPushView.as_view(), name="sync-push"),
]
