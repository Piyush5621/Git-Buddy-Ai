from django.urls import include, path
from reviews.views import GitHubWebhookView, server_portal_view

from .health import ready

urlpatterns = [
    path("health/ready/", ready),
    path("", server_portal_view, name="server-portal"),
    path("portal/", server_portal_view, name="server-portal-alias"),
    path("api/", include("reviews.urls")),
    path("webhooks/github/", GitHubWebhookView.as_view()),
    path("webhooks/github", GitHubWebhookView.as_view()),
]
