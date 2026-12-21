from django.conf import settings
from django.db import models


class Workplace(models.Model):
    """One person's workplace: their «Избранное» (apps/ui/favorites.py).

    No row yet: the person sees the favorites of their roles (apps/ui/roles.py). The row appears
    when they add or remove a page for the first time, and from then on the list is theirs.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workplace", verbose_name="пользователь"
    )
    # [{"url": "/cash/in/", "title": "Поступления в кассу"}, ...] in the order the person keeps them.
    favorites = models.JSONField("избранное", default=list, blank=True)
    updated_at = models.DateTimeField("изменено", auto_now=True)

    class Meta:
        verbose_name = "рабочее место"
        verbose_name_plural = "рабочие места"

    def __str__(self):
        return f"Рабочее место {self.user}"
