from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/v1/", include("api.urls")),
    path("", include("dashboard.urls")),
]

handler403 = "dashboard.views_core.permission_denied"
handler404 = "dashboard.views_core.page_not_found"
handler500 = "dashboard.views_core.server_error"

if settings.DEBUG:
    from django.conf.urls.static import static

    # APKs are deliberately not served from MEDIA_URL; the API download endpoint
    # validates a short-lived signed token first.
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
