import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values, load_dotenv

from config.companies import company_settings, find_company, load_companies, secrets_directory

BASE_DIR = Path(__file__).resolve().parent.parent

# ERP_COMPANY=<code> runs one company of config/companies.json with its own secrets file
# (<ERP_SECRETS_DIR>/<code>.env): database, password, SECRET_KEY. .env is not read then, so a
# line missing there can never fall back to another company's database.
# Without ERP_COMPANY everything comes from .env, as before, with every section on.
ERP_COMPANIES = load_companies()
ERP_COMPANY_CODE = os.environ.get("ERP_COMPANY", "").strip()
if ERP_COMPANY_CODE:
    _company = find_company(ERP_COMPANY_CODE, ERP_COMPANIES)
    _secrets = secrets_directory(BASE_DIR, os.environ) / f"{ERP_COMPANY_CODE}.env"
    if not _secrets.is_file():
        raise ImproperlyConfigured(f"Нет файла секретов {_secrets} для предприятия {ERP_COMPANY_CODE}.")
    ENV = {name: value for name, value in dotenv_values(_secrets).items() if value is not None}
    _missing = [
        name
        for name in ("DJANGO_SECRET_KEY", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")
        if not ENV.get(name)
    ]
    if _missing:
        raise ImproperlyConfigured(f"В {_secrets} не задано: {', '.join(_missing)}.")
else:
    _company = None
    load_dotenv(BASE_DIR / ".env")
    ENV = os.environ
# ERP_COMPANY, ERP_SECTIONS, ERP_NUMBER_PREFIX, ERP_DEFAULT_STATION and the cookie names.
globals().update(company_settings(_company))

SECRET_KEY = ENV.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY.startswith("replace-"):
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY in .env before starting Django.")
DEBUG = ENV.get("DJANGO_DEBUG", "false").lower() == "true"
# Set to false only where the site is opened over plain http, as on the Windows
# server at http://127.0.0.1:8000. A browser does not keep Secure cookies there.
HTTPS = ENV.get("DJANGO_HTTPS", "true").strip().lower() == "true"
ALLOWED_HOSTS = [h.strip() for h in ENV.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
# Tailscale serve takes https from a phone and passes plain http on to 127.0.0.1. The browser's
# Origin is then https while Django sees http, and sign-in gets 403 unless the address is here.
CSRF_TRUSTED_ORIGINS = [o.strip() for o in ENV.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
INSTALLED_APPS = [
    "apps.core",
    "apps.inventory",
    "apps.procurement",
    "apps.sales",
    "apps.finance",
    "apps.production",
    "apps.quality",
    "apps.ui",
    "apps.onec",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
AUTH_USER_MODEL = "core.User"
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware", "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.ui.middleware.EmbeddedMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages", "apps.core.context_processors.workspace",
        "apps.ui.companies.company_context",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
_database = ENV.get("POSTGRES_DB", "ebb_holding_2026")
# scripts\deploy.ps1 first migrates a temporary copy of each company database. Only such a
# copy of this company's own database may replace its name.
_trial = os.environ.get("ERP_TRIAL_DATABASE", "").strip()
if _trial:
    if not ERP_COMPANY_CODE or not _trial.startswith(f"{_database}_trial_"):
        raise ImproperlyConfigured(f"ERP_TRIAL_DATABASE должна быть копией {_database}_trial_… этого предприятия.")
    _database = _trial
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": _database,
    "USER": ENV.get("POSTGRES_USER", "ebb_app"),
    "PASSWORD": ENV.get("POSTGRES_PASSWORD", ""),
    "HOST": ENV.get("POSTGRES_HOST", "127.0.0.1"),
    "PORT": ENV.get("POSTGRES_PORT", "55432"),
    "CONN_MAX_AGE": 0,
    "TEST": {"NAME": f"test_{_database}" if ERP_COMPANY_CODE else "test_ebb_erp"},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "ru"
LANGUAGES = [("ru", "Русский")]
TIME_ZONE = "Asia/Bishkek"
# Dates as ДД/ММ/ГГГГ: config/formats/ru/formats.py overrides the Russian locale.
FORMAT_MODULE_PATH = ["config.formats"]
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# Links to CSS and scripts carry the file's change time, so a rebuilt app.css
# reaches the browser at once instead of an old copy from its cache.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "apps.ui.static_storage.VersionedStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "workspace"
LOGOUT_REDIRECT_URL = "login"
# Messages live in the session, not in a cookie of their own: a cookie named "messages" is
# shared by every port of 127.0.0.1, and one company's message would show up in another.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = HTTPS and not DEBUG
CSRF_COOKIE_SECURE = HTTPS and not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
# Workplace tabs are iframes of this same site. Other sites still cannot frame it.
X_FRAME_OPTIONS = "SAMEORIGIN"
# By default Django keeps no trace of a 500 error when DEBUG is false. The text
# goes to stderr, which the Windows service writes to its log file.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"line": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"stderr": {
        "class": "logging.StreamHandler", "level": "INFO" if DEBUG else "WARNING", "formatter": "line",
    }},
    "loggers": {"django": {"handlers": ["stderr"], "level": "INFO", "propagate": False}},
}
