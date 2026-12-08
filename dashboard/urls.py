from __future__ import annotations

from django.urls import path

from dashboard import views_accounts, views_auth, views_core, views_customers, views_devices
from dashboard import views_licenses, views_notifications, views_partners, views_reactivations, views_releases

app_name = "dashboard"

urlpatterns = [
    path("", views_core.HomeView.as_view(), name="home"),
    path("search/", views_core.SearchView.as_view(), name="search"),
    path("expiring/", views_core.ExpiringView.as_view(), name="expiring"),
    path("reports/", views_core.ReportsView.as_view(), name="reports"),
    path("audit/", views_core.AuditView.as_view(), name="audit"),
    path("settings/", views_core.SettingsView.as_view(), name="settings"),
    # Partners
    path("partners/", views_partners.PartnerListView.as_view(), name="partners"),
    path("partners/new/", views_partners.PartnerFormView.as_view(), name="partner_create"),
    path("partners/import/", views_partners.PartnerImportView.as_view(), name="partner_import"),
    path("partners/<uuid:pk>/", views_partners.PartnerDetailView.as_view(), name="partner_detail"),
    path("partners/<uuid:pk>/edit/", views_partners.PartnerFormView.as_view(edit=True), name="partner_edit"),
    path("partners/<uuid:pk>/archive/", views_partners.PartnerArchiveView.as_view(), name="partner_archive"),
    # Customers
    path("customers/", views_customers.CustomerListView.as_view(), name="customers"),
    path("customers/new/", views_customers.CustomerFormView.as_view(), name="customer_create"),
    path("customers/import/", views_customers.CustomerImportView.as_view(), name="customer_import"),
    path("customers/<uuid:pk>/", views_customers.CustomerDetailView.as_view(), name="customer_detail"),
    path("customers/<uuid:pk>/edit/", views_customers.CustomerFormView.as_view(edit=True), name="customer_edit"),
    path("customers/<uuid:pk>/archive/", views_customers.CustomerArchiveView.as_view(), name="customer_archive"),
    path("customers/<uuid:pk>/move/", views_customers.CustomerMoveView.as_view(), name="customer_move"),
    # Licenses
    path("licenses/", views_licenses.LicenseListView.as_view(), name="licenses"),
    path("licenses/new/", views_licenses.LicenseCreateView.as_view(), name="license_create"),
    path("licenses/<uuid:pk>/", views_licenses.LicenseDetailView.as_view(), name="license_detail"),
    path("licenses/<uuid:pk>/edit/", views_licenses.LicenseEditView.as_view(), name="license_edit"),
    path("licenses/<uuid:pk>/policy/", views_licenses.LicensePolicyView.as_view(), name="license_policy"),
    path("licenses/<uuid:pk>/extend/", views_licenses.LicenseExtendView.as_view(), name="license_extend"),
    path("licenses/<uuid:pk>/replace/", views_licenses.LicenseReplaceView.as_view(), name="license_replace"),
    path("licenses/<uuid:pk>/code/", views_licenses.LicenseCodeView.as_view(), name="license_code"),
    path("licenses/<uuid:pk>/<str:action>/", views_licenses.LicenseActionView.as_view(), name="license_action"),
    # Devices / activations
    path("activations/", views_devices.ActivationListView.as_view(), name="activations"),
    path("activations/<uuid:pk>/", views_devices.ActivationDetailView.as_view(), name="activation_detail"),
    path("activations/<uuid:pk>/block/", views_devices.ActivationBlockView.as_view(), name="activation_block"),
    path("activations/<uuid:pk>/release/", views_devices.ActivationReleaseView.as_view(), name="activation_release"),
    path("activations/<uuid:pk>/rename/", views_devices.ActivationEditView.as_view(), name="activation_rename"),
    # Reactivation
    path("reactivations/", views_reactivations.ReactivationListView.as_view(), name="reactivations"),
    path("reactivations/<uuid:pk>/", views_reactivations.ReactivationDetailView.as_view(), name="reactivation_detail"),
    path("reactivations/<uuid:pk>/<str:action>/", views_reactivations.ReactivationActionView.as_view(), name="reactivation_action"),
    # Notifications
    path("notifications/", views_notifications.NotificationListView.as_view(), name="notifications"),
    path("notifications/new/", views_notifications.NotificationCreateView.as_view(), name="notification_create"),
    path("notifications/<uuid:pk>/", views_notifications.NotificationDetailView.as_view(), name="notification_detail"),
    path("notifications/<uuid:pk>/<str:action>/", views_notifications.NotificationActionView.as_view(), name="notification_action"),
    # Releases
    path("releases/", views_releases.ReleaseListView.as_view(), name="releases"),
    path("releases/new/", views_releases.ReleaseCreateView.as_view(), name="release_create"),
    path("releases/<uuid:pk>/", views_releases.ReleaseDetailView.as_view(), name="release_detail"),
    path("releases/<uuid:pk>/<str:action>/", views_releases.ReleaseActionView.as_view(), name="release_action"),
    # Accounts
    path("accounts/users/", views_accounts.AccountListView.as_view(), name="accounts"),
    path("accounts/roles/", views_accounts.RoleTemplateListView.as_view(), name="role_templates"),
    path("accounts/roles/new/", views_accounts.RoleTemplateFormView.as_view(), name="role_template_create"),
    path("accounts/roles/<int:pk>/edit/", views_accounts.RoleTemplateFormView.as_view(), name="role_template_edit"),
    path("accounts/users/new/", views_accounts.AccountFormView.as_view(), name="account_create"),
    path("accounts/users/<int:pk>/", views_accounts.AccountDetailView.as_view(), name="account_detail"),
    path("accounts/users/<int:pk>/edit/", views_accounts.AccountFormView.as_view(edit=True), name="account_edit"),
    path("accounts/users/<int:pk>/toggle/", views_accounts.AccountToggleView.as_view(), name="account_toggle"),
    path("accounts/users/<int:pk>/invite/", views_accounts.AccountInviteResendView.as_view(), name="account_invite"),
    path("accounts/users/<int:pk>/reset-mfa/", views_accounts.AccountResetMfaView.as_view(), name="account_reset_mfa"),
    path("accounts/users/<int:pk>/sessions/<int:session_id>/revoke/", views_accounts.AccountRevokeSessionView.as_view(), name="account_revoke_session"),
    # Authentication / account security
    path("accounts/login/", views_auth.login_view, name="login"),
    path("accounts/logout/", views_auth.logout_view, name="logout"),
    path("accounts/mfa/", views_auth.mfa_verify_view, name="mfa_verify"),
    path("accounts/mfa/setup/", views_auth.mfa_setup_view, name="mfa_setup"),
    path("accounts/mfa/disable/", views_auth.mfa_disable_view, name="mfa_disable"),
    path("accounts/step-up/", views_auth.step_up_view, name="step_up"),
    path("accounts/password/change/", views_auth.password_change_view, name="password_change"),
    path("accounts/password/reset/", views_auth.password_reset_request_view, name="password_reset"),
    path("accounts/password/reset/<str:token>/", views_auth.password_reset_confirm_view, name="password_reset_confirm"),
    path("accounts/invite/<str:token>/", views_auth.invite_accept_view, name="invite_accept"),
    path("accounts/profile/", views_auth.profile_view, name="profile"),
    path("accounts/sessions/<int:session_id>/revoke/", views_auth.revoke_session_view, name="revoke_session"),
    path("i18n/setlang/", views_auth.set_language_view, name="set_language"),
]
