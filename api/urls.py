from __future__ import annotations

from django.urls import path

from api import views

urlpatterns = [
    path("health", views.HealthView.as_view(), name="health"),
    path("auth/challenge", views.ChallengeView.as_view(), name="challenge"),
    path("activation", views.ActivationView.as_view(), name="activation"),
    path("sync", views.SyncView.as_view(), name="sync"),
    path("updates/<uuid:release_id>/download", views.UpdateDownloadView.as_view(), name="update_download"),
]
