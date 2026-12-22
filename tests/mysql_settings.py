"""MySQL settings for the versioned command integration tests."""

from os import environ

from tests.settings import DEFAULT_AUTO_FIELD as DEFAULT_AUTO_FIELD, SECRET_KEY as SECRET_KEY, USE_TZ as USE_TZ

INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "tests"]

mysql = {
    "ENGINE": "django.db.backends.mysql",
    "HOST": environ.get("APIBASE_TEST_MYSQL_HOST", "127.0.0.1"),
    "PORT": environ["APIBASE_TEST_MYSQL_PORT"],
    "USER": environ["APIBASE_TEST_MYSQL_USER"],
    "PASSWORD": environ["APIBASE_TEST_MYSQL_PASSWORD"],
    "OPTIONS": {"charset": "utf8mb4"},
    "TEST": {"MIGRATE": False},
}
DATABASES = {alias: {**mysql, "NAME": f"apibase_{alias}"} for alias in ("default", "nested")}
