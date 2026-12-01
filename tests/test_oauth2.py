import base64
import hashlib
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast
from uuid import uuid4

from django.contrib.auth.models import Permission, User
from django.test import Client, override_settings
from django.urls import path
from django.utils import timezone

import graphene
import pytest
from oauth2_provider.contrib.rest_framework import TokenHasReadWriteScope
from oauth2_provider.models import get_access_token_model, get_application_model, get_grant_model
from oauth2_provider.views import TokenView
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apibase.oauth2 import IsAuthenticatedSession, TokenHasReadScope, UserBearerAuthentication
from apibase.views import DRFAuthenticatedGraphQLView

AUTHENTICATION_CLASSES = (UserBearerAuthentication, SessionAuthentication)
REDIRECT_URI = "https://client.example/callback"


class CanViewGroups(BasePermission):
    def has_permission(self, request: Request, view: APIView) -> bool:
        return request.user.has_perm("auth.view_group")


class Query(graphene.ObjectType):
    iam = graphene.String(required=True)

    @staticmethod
    def resolve_iam(root: Any, info: graphene.ResolveInfo) -> str:
        return cast(str, info.context.user.username)


class GraphQLView(DRFAuthenticatedGraphQLView):
    authentication_classes = AUTHENTICATION_CLASSES
    permission_classes = (IsAuthenticatedSession | TokenHasReadScope, CanViewGroups)


class ForbiddenUserBearerAuthentication(UserBearerAuthentication):
    invalid_user_exception = PermissionDenied


@api_view(["GET", "POST"])
@authentication_classes(AUTHENTICATION_CLASSES)
@permission_classes((IsAuthenticatedSession | TokenHasReadWriteScope, CanViewGroups))
def rest_view(request: Request) -> Response:
    return Response({"iam": request.user.username})


schema = graphene.Schema(query=Query)
urlpatterns = [
    path("token/", TokenView.as_view()),
    path("rest/", rest_view),
    path("graphql/", GraphQLView.as_view(schema=schema, middleware=())),
    path("default-graphql/", DRFAuthenticatedGraphQLView.as_view(schema=schema, middleware=())),
    path(
        "scoped-graphql/",
        DRFAuthenticatedGraphQLView.as_view(
            schema=schema,
            middleware=(),
            authentication_classes=(ForbiddenUserBearerAuthentication, SessionAuthentication),
            permission_classes=(IsAuthenticatedSession | TokenHasReadScope, CanViewGroups),
        ),
    ),
]

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def configure_requests() -> Iterator[None]:
    with override_settings(ROOT_URLCONF=__name__):
        yield


def issue_token(*, owner: User, user: User | None, scope: str) -> str:
    application_model = get_application_model()
    application = application_model.objects.create(
        user=owner,
        client_type=application_model.CLIENT_CONFIDENTIAL,
        authorization_grant_type=(
            application_model.GRANT_CLIENT_CREDENTIALS if user is None else application_model.GRANT_AUTHORIZATION_CODE
        ),
        redirect_uris=REDIRECT_URI,
        client_secret="test-client-secret",
    )
    data = {
        "client_id": application.client_id,
        "client_secret": "test-client-secret",
        "scope": scope,
    }
    if user is None:
        data["grant_type"] = "client_credentials"
    else:
        code = uuid4().hex
        verifier = "a" * 43
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        get_grant_model().objects.create(
            application=application,
            user=user,
            code=code,
            expires=timezone.now() + timedelta(minutes=5),
            redirect_uri=REDIRECT_URI,
            scope=scope,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        data.update(grant_type="authorization_code", code=code, code_verifier=verifier, redirect_uri=REDIRECT_URI)
    response = Client().post("/token/", data)
    assert response.status_code == 200, response.content
    return cast(str, response.json()["access_token"])


@pytest.fixture
def people() -> tuple[User, User]:
    owner = User.objects.create_superuser("owner")
    member = User.objects.create_user("member")
    return owner, member


def graphql_query(client: Client, *, url: str = "/graphql/", **extra: str) -> Any:
    return client.post(url, {"query": "{ iam }"}, content_type="application/json", **extra)


def test_session_and_issued_bearer_apply_the_same_identity_and_app_permission(people: tuple[User, User]) -> None:
    owner, member = people
    session = Client()
    session.force_login(member)
    bearer = Client()
    bearer.defaults["HTTP_AUTHORIZATION"] = f"Bearer {issue_token(owner=owner, user=member, scope='read write')}"

    for client in (session, bearer):
        assert client.get("/rest/").status_code == 403
        assert graphql_query(client).status_code == 403

    member.user_permissions.add(Permission.objects.get(content_type__app_label="auth", codename="view_group"))
    for client in (session, bearer):
        rest = client.get("/rest/")
        graphql = graphql_query(client)
        assert rest.status_code == graphql.status_code == 200
        assert rest.json() == graphql.json()["data"] == {"iam": "member"}

    session.force_login(owner)
    assert session.get("/rest/").json() == graphql_query(session).json()["data"] == {"iam": "owner"}
    assert session.get("/rest/", **bearer.defaults).json() == {"iam": "member"}
    assert graphql_query(session, **bearer.defaults).json()["data"] == {"iam": "member"}
    owner_bearer = {"HTTP_AUTHORIZATION": f"Bearer {issue_token(owner=member, user=owner, scope='read write')}"}
    assert bearer.get("/rest/", **owner_bearer).json() == {"iam": "owner"}
    assert graphql_query(bearer, **owner_bearer).json()["data"] == {"iam": "owner"}


@pytest.mark.parametrize(
    ("scope", "rest_read", "rest_write", "graphql_read"),
    [("read", 200, 403, 200), ("write", 403, 200, 403)],
)
def test_token_scope_is_required_even_with_an_authorized_session(
    people: tuple[User, User], scope: str, rest_read: int, rest_write: int, graphql_read: int
) -> None:
    owner, member = people
    token = issue_token(owner=member, user=owner, scope=scope)
    session = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    session.force_login(owner)

    assert session.get("/rest/").status_code == rest_read
    assert session.post("/rest/").status_code == rest_write
    assert graphql_query(session).status_code == graphql_read


@pytest.mark.parametrize("case", ["userless", "expired", "inactive", "invalid", "malformed"])
def test_invalid_bearer_does_not_fall_back_to_valid_session(people: tuple[User, User], case: str) -> None:
    owner, member = people
    if case == "malformed":
        header = "Bearer"
    elif case == "invalid":
        header = "Bearer unknown"
    else:
        user = None if case == "userless" else member
        token = issue_token(owner=owner, user=user, scope="read write")
        if case == "expired":
            get_access_token_model().objects.filter(token=token).update(expires=timezone.now() - timedelta(seconds=1))
        if case == "inactive":
            User.objects.filter(pk=member.pk).update(is_active=False)
        header = f"Bearer {token}"

    session = Client(HTTP_AUTHORIZATION=header)
    session.force_login(owner)
    for response in (session.get("/rest/"), graphql_query(session)):
        assert response.status_code == 401
        assert response["WWW-Authenticate"].startswith("Bearer ")

    response = graphql_query(session, url="/scoped-graphql/")
    assert response.status_code == (403 if case in {"userless", "inactive"} else 401)


def test_default_graphql_view_requires_an_authenticated_user(people: tuple[User, User]) -> None:
    _, member = people
    client = Client()
    assert graphql_query(client, url="/default-graphql/").status_code == 401
    client.force_login(member)
    assert graphql_query(client, url="/default-graphql/").json() == {"data": {"iam": "member"}}


def test_graphql_view_accepts_per_url_authentication_and_permissions(people: tuple[User, User]) -> None:
    owner, member = people
    client = Client(HTTP_AUTHORIZATION=f"Bearer {issue_token(owner=owner, user=member, scope='read')}")
    assert graphql_query(client, url="/scoped-graphql/").status_code == 403
    member.user_permissions.add(Permission.objects.get(content_type__app_label="auth", codename="view_group"))
    assert graphql_query(client, url="/scoped-graphql/").json() == {"data": {"iam": "member"}}
