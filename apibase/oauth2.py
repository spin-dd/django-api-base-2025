"""DRF authentication and scope permissions for apps that use Django OAuth Toolkit."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from oauth2_provider.contrib.rest_framework import OAuth2Authentication, TokenHasScope
from oauth2_provider.settings import oauth2_settings
from rest_framework.authentication import SessionAuthentication, get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request

if TYPE_CHECKING:
    from rest_framework.views import APIView


class UserBearerAuthentication(OAuth2Authentication):
    """Authenticate an active token user and reject invalid Bearer headers before session auth."""

    invalid_user_exception: type[APIException] = AuthenticationFailed

    def authenticate(self, request: Request) -> tuple[Any, Any] | None:
        authorization = get_authorization_header(request).split()
        if not authorization or authorization[0].lower() != b"bearer":
            return None

        if len(authorization) != 2:
            raise AuthenticationFailed()
        authenticated = super().authenticate(request)
        if authenticated is None:
            raise AuthenticationFailed()

        _, token = authenticated
        user = token.user
        if user is None or not user.is_active:
            raise self.invalid_user_exception()
        return user, token


class IsAuthenticatedSession(IsAuthenticated):
    """Compose with a DOT scope permission to permit active Django sessions."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return isinstance(request.successful_authenticator, SessionAuthentication) and super().has_permission(
            request, view
        )


class TokenHasReadScope(TokenHasScope):
    """Require the configured read scope on an endpoint that uses POST for reads."""

    def get_scopes(self, request: Request, view: APIView) -> list[str]:
        return [oauth2_settings.READ_SCOPE]
