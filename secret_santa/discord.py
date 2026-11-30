from datetime import timedelta
from hashlib import blake2s
from math import ceil
from secrets import token_hex
from urllib.parse import urljoin

import requests
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from allianceauth.services.hooks import get_extension_logger

from .models import DiscordNotification, DiscordSettings, Entry
from .permissions import can_access

logger = get_extension_logger(__name__)

API_URL = "https://discord.com/api/v10/"
BACKOFF_KEY = "secret_santa.discord_backoff_until"
MAX_ATTEMPTS = 5


def configured_guild_id():
    if not apps.is_installed("aadiscordmultiverse") or not getattr(settings, "DISCORD_BOT_TOKEN", ""):
        return None
    guild_id = DiscordSettings.objects.filter(pk=DiscordSettings.singleton_instance_id).values_list("guild_id", flat=True).first()
    if guild_id:
        guilds = apps.get_model("aadiscordmultiverse", "DiscordManagedServer")
        if guilds.objects.filter(pk=guild_id).exists():
            return guild_id
    return None


def queue_discord_notifications(entries):
    guild_id = configured_guild_id()
    if guild_id:
        now = timezone.now()
        DiscordNotification.objects.bulk_create([
            DiscordNotification(entry=entry, guild_id=guild_id, next_attempt_at=now)
            for entry in entries
        ])


def discord_backoff_until():
    return cache.get(BACKOFF_KEY)


def _linked_discord_id(user_id, guild_id):
    links = apps.get_model("aadiscordmultiverse", "MultiDiscordUser").objects.filter(guild_id=guild_id)
    ids = list(links.filter(user_id=user_id).values_list("uid", flat=True).distinct()[:2])
    if len(ids) == 1 and not links.filter(uid=ids[0]).exclude(user_id=user_id).exists():
        return ids[0]
    return None


def _post(route, payload):
    response = requests.post(
        urljoin(API_URL, route),
        headers={
            "Authorization": f"Bot {settings.DISCORD_BOT_TOKEN}",
            "User-Agent": "DiscordBot (https://github.com/Redone0001/aa-secret-santa, 0.2)",
        },
        json=payload,
        timeout=(5, 10),
        allow_redirects=False,
    )
    response.raise_for_status()
    return response.json()


def _send_direct_message(discord_id, content, nonce):
    channel = _post("users/@me/channels", {"recipient_id": str(discord_id)})
    channel_id = str(channel.get("id", ""))
    recipients = {str(user.get("id", "")) for user in channel.get("recipients", [])}
    if channel.get("type") != 1 or not channel_id.isdecimal() or recipients != {str(discord_id)}:
        raise requests.exceptions.RequestException("Discord did not return the expected private channel")

    _post(f"channels/{channel_id}/messages", {
        "content": content,
        "allowed_mentions": {"parse": []},
        "flags": 4,
        "nonce": nonce,
        "enforce_nonce": True,
    })


def _inline_text(value):
    return " ".join(value.split()).replace("`", "’")


def _send_assignment(entry, discord_id, notification_id):
    santee_url = urljoin(settings.SITE_URL, reverse("secret_santa:my_santee"))
    content = (
        f"🎁 **Secret Santa assignment**\n"
        f"Exchange `{_inline_text(entry.session.title)}`\n"
        f"You’re gifting to `{_inline_text(entry.santee.character_name)}`.\n"
        f"Open My Secret Santee in Alliance Auth to read their wish. <{santee_url}>"
    )
    nonce_input = f"{settings.SITE_URL}:{notification_id}:{discord_id}".encode()
    _send_direct_message(discord_id, content, blake2s(nonce_input, digest_size=12).hexdigest())


def _retry_after(response):
    try:
        seconds = response.headers.get("Retry-After")
        if seconds is None:
            seconds = response.json().get("retry_after", 60)
        return max(1, ceil(float(seconds)))
    except (AttributeError, OverflowError, TypeError, ValueError):
        return 60


def _pause_discord_delivery(seconds):
    now = timezone.now()
    retry_at = max(now + timedelta(seconds=seconds), discord_backoff_until() or now)
    cache.set(BACKOFF_KEY, retry_at, timeout=ceil((retry_at - now).total_seconds()))
    return retry_at


def send_test_dm(user_id):
    guild_id = configured_guild_id()
    if not guild_id:
        raise ValidationError("Save a managed Discord server and configure its Multiverse bot before sending a test DM.")

    discord_id = _linked_discord_id(user_id, guild_id)
    if discord_id is None:
        raise ValidationError("Link your Discord account to the selected server before sending a test DM.")

    backoff = discord_backoff_until()
    if backoff and backoff > timezone.now():
        raise ValidationError("Discord delivery is temporarily paused. Try again after the cooldown.")

    content = "🎁 **Secret Santa test DM**\nYour linked Discord account can receive Secret Santa messages."
    try:
        _send_direct_message(discord_id, content, token_hex(12))
    except requests.exceptions.RequestException as error:
        status_code = error.response.status_code if error.response is not None else None
        if status_code == 429:
            _pause_discord_delivery(_retry_after(error.response))
            message = "Discord is rate-limiting requests. Try again after the cooldown."
        elif status_code == 401:
            message = "Discord rejected the Multiverse bot token. Check the token and try again."
        elif status_code in (403, 404):
            message = "Discord could not deliver the test DM. Check that you share a server with the bot and can receive DMs."
        else:
            logger.warning("Secret Santa test DM failed (HTTP %s)", status_code)
            message = "Discord could not deliver the test DM. Try again shortly."
        raise ValidationError(message) from error


def _record_error(notification, error):
    status_code = error.response.status_code if error.response is not None else None
    if status_code in (401, 429):
        delay = 900 if status_code == 401 else _retry_after(error.response)
        notification.next_attempt_at = _pause_discord_delivery(delay)
        if status_code == 401:
            logger.warning("Discord rejected the Multiverse bot token. Secret Santa DMs are paused for 15 minutes.")
    elif status_code in (403, 404):
        notification.status = DiscordNotification.Status.SKIPPED
        logger.info("Discord could not deliver Secret Santa notification %s", notification.pk)
    else:
        notification.attempts += 1
        if notification.attempts < MAX_ATTEMPTS and (status_code is None or status_code >= 500):
            notification.next_attempt_at = timezone.now() + timedelta(minutes=2 ** (notification.attempts - 1))
        else:
            notification.status = DiscordNotification.Status.FAILED
            logger.warning("Secret Santa Discord notification %s failed (HTTP %s)", notification.pk, status_code)


@transaction.atomic
def deliver_discord_notification(notification_id, lease, guild_id):
    notification = DiscordNotification.objects.select_for_update().filter(
        pk=notification_id, guild_id=guild_id, status=DiscordNotification.Status.PENDING,
        next_attempt_at=lease,
    ).first()
    if notification is None:
        return

    backoff = discord_backoff_until()
    if backoff and backoff > timezone.now():
        notification.next_attempt_at = backoff
        notification.save(update_fields=["next_attempt_at"])
        return

    entry = Entry.objects.select_related("user", "santee", "session").get(pk=notification.entry_id)
    discord_id = None
    if entry.santee_id and entry.user and entry.user.is_active and can_access(entry.user):
        discord_id = _linked_discord_id(entry.user_id, notification.guild_id)

    if discord_id is None:
        notification.status = DiscordNotification.Status.SKIPPED
    else:
        try:
            _send_assignment(entry, discord_id, notification.pk)
        except requests.exceptions.RequestException as error:
            _record_error(notification, error)
        else:
            notification.status = DiscordNotification.Status.SENT

    notification.save(update_fields=["status", "attempts", "next_attempt_at"])
