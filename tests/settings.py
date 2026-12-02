"""Django settings module for the test suite.

pytest-django activates only when a settings module is configured (via
``[tool.pytest.ini_options] DJANGO_SETTINGS_MODULE``). Pointing it here lets
pytest-django manage the test database — creating tables for the ``tests`` app
through ``migrate --run-syncdb`` (since ``MIGRATION_MODULES`` disables
migrations for it) — so that ``@pytest.mark.django_db`` works and DB-backed
tests have real tables.

pytest-django sets up Django early (``pytest_load_initial_conftests``), before
any conftest import triggers ``import apibase`` during collection, so the
graphene-django converter auto-registration in ``apibase/__init__.py`` still
runs against configured settings.
"""

from importlib.util import find_spec

from django.core.management.utils import get_random_secret_key

DEBUG = True
SECRET_KEY = get_random_secret_key()

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    },
    "nested": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    },
}

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "oauth2_provider",
    "tests",
]

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apibase.oauth2.UserBearerAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
}
if find_spec("drf_spectacular"):
    REST_FRAMEWORK["DEFAULT_SCHEMA_CLASS"] = "drf_spectacular.openapi.AutoSchema"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# No migrations for the tests app — tables are created directly from model
# definitions via ``migrate --run-syncdb``. Keeps the fixture lightweight and
# avoids shipping throwaway migration files.
MIGRATION_MODULES = {"tests": None}

USE_TZ = True
