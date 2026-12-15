import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_wsgi_application()

# The service does not start on a database of another company (apps/core/company_guard.py).
from django.db import connections  # noqa: E402

from apps.core.company_guard import verify  # noqa: E402

try:
    verify()
finally:
    connections.close_all()
