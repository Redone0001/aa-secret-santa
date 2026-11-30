from django.conf import settings
from django.db import models
from django.utils import timezone
from solo.models import SingletonModel


class ExchangeSession(models.Model):
    class DrawStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        MATCHED = "matched", "Assignments ready"
        TOO_FEW = "too_few", "Too few participants"

    title = models.CharField(max_length=120)
    details = models.TextField(max_length=1000, blank=True)
    closes_at = models.DateTimeField()
    draw_status = models.CharField(
        max_length=12, choices=DrawStatus.choices, default=DrawStatus.PENDING,
    )

    class Meta:
        ordering = ("-closes_at", "-pk")
        indexes = [models.Index(fields=["draw_status", "closes_at"], name="santa_draw_due_idx")]
        default_permissions = ()
        permissions = (
            ("basic_access", "Can join Secret Santa exchanges"),
            ("manage_sessions", "Can create Secret Santa sessions"),
        )

    @property
    def is_open(self):
        return self.draw_status == self.DrawStatus.PENDING and timezone.now() < self.closes_at

    def __str__(self):
        return self.title


class Entry(models.Model):
    session = models.ForeignKey(ExchangeSession, on_delete=models.CASCADE, related_name="entries")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    character_id = models.PositiveBigIntegerField()
    character_name = models.CharField(max_length=254)
    wish = models.TextField(max_length=2000, blank=True)
    santee = models.OneToOneField(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="santa",
    )

    class Meta:
        default_permissions = ("view",)
        verbose_name = "registration"
        constraints = [
            models.UniqueConstraint(fields=["session", "user"], name="santa_unique_user"),
            models.UniqueConstraint(fields=["session", "character_id"], name="santa_unique_character"),
        ]

    def __str__(self):
        return self.character_name


class DiscordSettings(SingletonModel):
    guild_id = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        default_permissions = ("change", "view")
        verbose_name = "Discord settings"

    def __str__(self):
        return "Secret Santa Discord settings"


class DiscordNotification(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    entry = models.OneToOneField(Entry, on_delete=models.CASCADE, related_name="discord_notification")
    guild_id = models.PositiveBigIntegerField()
    status = models.CharField(max_length=7, choices=Status.choices, default=Status.PENDING)
    next_attempt_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        default_permissions = ()
        indexes = [models.Index(fields=["guild_id", "status", "next_attempt_at"], name="santa_discord_due_idx")]
