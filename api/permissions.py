
import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class APIKeyPermission(BasePermission):
    """
    Allows local development without an API key.
    When API_REQUIRE_KEY=True, requires X-API-Key.
    """

    message = "A valid API key is required."

    def has_permission(self, request, view):
        # Allow requests during local development.
        if not getattr(settings, "API_REQUIRE_KEY", False):
            return True

        expected_key = getattr(settings, "API_ACCESS_KEY", "")
        provided_key = request.headers.get("X-API-Key", "")

        if not expected_key or not provided_key:
            return False

        return hmac.compare_digest(
            expected_key.encode("utf-8"),
            provided_key.encode("utf-8"),
        )
