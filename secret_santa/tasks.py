from datetime import timedelta

from django.utils import timezone

from allianceauth.services.hooks import get_extension_logger
from celery import shared_task

from .discord import configured_guild_id, deliver_discord_notification, discord_backoff_until
from .models import DiscordNotification
from .services import due_sessions, finalize_session

logger = get_extension_logger(__name__)


@shared_task
def finalize_due_sessions():
    finalized = 0
    for session_id in due_sessions().values_list("pk", flat=True):
        finalized += finalize_session(session_id)
    if finalized:
        logger.info("Finalized %s Secret Santa exchange(s)", finalized)

    guild_id = configured_guild_id()
    now = timezone.now()
    backoff = discord_backoff_until() if guild_id else None
    if not guild_id or (backoff and backoff > now):
        return

    ready = DiscordNotification.objects.filter(
        guild_id=guild_id, status=DiscordNotification.Status.PENDING, next_attempt_at__lte=now,
    ).order_by("next_attempt_at", "pk")
    # A lease prevents overlapping scheduler runs from queuing duplicate work and expires if a job is lost.
    lease = now + timedelta(minutes=5)
    for notification_id in list(ready.values_list("pk", flat=True)[:200]):
        if ready.filter(pk=notification_id).update(next_attempt_at=lease):
            send_discord_notification.delay(notification_id, lease.isoformat())


@shared_task(rate_limit="120/m", ignore_result=True)
def send_discord_notification(notification_id, lease):
    guild_id = configured_guild_id()
    if guild_id:
        deliver_discord_notification(notification_id, lease, guild_id)
