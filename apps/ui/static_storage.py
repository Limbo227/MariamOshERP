"""Static file links that change when the file changes.

Every {% static %} link gets ?v=<time the file was last changed>. After
app.css or a script is rebuilt the link is new, so the browser fetches the
new file instead of showing pages with yesterday's styles from its cache.
"""

import os

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage


class VersionedStaticFilesStorage(StaticFilesStorage):
    def url(self, name):
        url = super().url(name)
        path = finders.find(name) if name else None
        if not path and name and self.exists(name):
            path = self.path(name)
        if not path:
            return url
        return f"{url}?v={int(os.path.getmtime(path))}"
