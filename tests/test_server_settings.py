"""Settings of the Windows server: plain http on 127.0.0.1 and static files without IIS."""

import runpy

import pytest
from django.conf import settings
from django.core.management import call_command
from django.templatetags.static import static
from django.test import Client


@pytest.mark.parametrize(
    ("debug", "https", "secure"),
    [
        ("false", None, True),
        ("false", "true", True),
        ("false", "false", False),
        ("true", "true", False),
        ("true", "false", False),
    ],
)
def test_cookies_are_secure_only_over_https_outside_debug(monkeypatch, debug, https, secure):
    # Keep this computer's .env out of the result.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("ERP_COMPANY", raising=False)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "test-only")
    monkeypatch.setenv("DJANGO_DEBUG", debug)
    if https is None:
        monkeypatch.delenv("DJANGO_HTTPS", raising=False)
    else:
        monkeypatch.setenv("DJANGO_HTTPS", https)
    values = runpy.run_path(str(settings.BASE_DIR / "config" / "settings.py"))
    assert values["SESSION_COOKIE_SECURE"] is secure
    assert values["CSRF_COOKIE_SECURE"] is secure


def test_collected_styles_open_by_their_versioned_address(settings, tmp_path):
    settings.DEBUG = False
    settings.STATIC_ROOT = tmp_path
    call_command("collectstatic", interactive=False, verbosity=0)
    url = static("css/app.css")
    assert "?v=" in url
    response = Client().get(url)
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/css")
    assert b"".join(response.streaming_content) == (tmp_path / "css" / "app.css").read_bytes()
