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


PHONE_HOST = "erp-server.example.ts.net"
PHONE_ORIGIN = f"https://{PHONE_HOST}:8443"


def settings_with_origins(monkeypatch, origins):
    # Keep this computer's .env out of the result.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("ERP_COMPANY", raising=False)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "test-only")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", f"127.0.0.1, {PHONE_HOST}")
    if origins is None:
        monkeypatch.delenv("DJANGO_CSRF_TRUSTED_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("DJANGO_CSRF_TRUSTED_ORIGINS", origins)
    return runpy.run_path(str(settings.BASE_DIR / "config" / "settings.py"))


@pytest.mark.parametrize(
    ("origins", "expected"),
    [
        (None, []),
        (f"{PHONE_ORIGIN}, https://other.example.ts.net:8444", [PHONE_ORIGIN, "https://other.example.ts.net:8444"]),
    ],
)
def test_trusted_origins_come_from_the_secrets_file(monkeypatch, origins, expected):
    assert settings_with_origins(monkeypatch, origins)["CSRF_TRUSTED_ORIGINS"] == expected


@pytest.mark.django_db
@pytest.mark.parametrize(("origins", "status"), [(PHONE_ORIGIN, 302), (None, 403)])
def test_sign_in_from_a_phone_needs_its_address_in_the_list(
    monkeypatch, settings, django_user_model, origins, status
):
    values = settings_with_origins(monkeypatch, origins)
    settings.ALLOWED_HOSTS = values["ALLOWED_HOSTS"]
    settings.CSRF_TRUSTED_ORIGINS = values["CSRF_TRUSTED_ORIGINS"]
    django_user_model.objects.create_user("phone", password="test-only-password")
    # As Tailscale serve passes it on: plain http, with the Host and Origin of the https address.
    client = Client(enforce_csrf_checks=True, HTTP_HOST=f"{PHONE_HOST}:8443")
    client.get("/login/")
    response = client.post(
        "/login/",
        {
            "username": "phone",
            "password": "test-only-password",
            "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
        },
        HTTP_ORIGIN=PHONE_ORIGIN,
    )
    assert response.status_code == status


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
