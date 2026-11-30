from secrets import SystemRandom

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .discord import queue_discord_notifications
from .models import Entry, ExchangeSession


def main_character(user):
    return getattr(getattr(user, "profile", None), "main_character", None)


@transaction.atomic
def save_application(session_id, user, wish):
    session = ExchangeSession.objects.select_for_update().get(pk=session_id)
    if not session.is_open:
        raise ValidationError("Signups for this exchange have closed.")

    entry = session.entries.filter(user=user).first()
    if entry:
        entry.wish = wish
        entry.save(update_fields=["wish"])
        return False

    character = main_character(user)
    if character is None:
        raise ValidationError("Set a main EVE character in Alliance Auth before joining an exchange.")

    entry = session.entries.filter(character_id=character.character_id).first()
    if entry and entry.user_id is not None:
        raise ValidationError("This EVE character is already signed up for this exchange.")

    # A character can sign up again if its former Auth account was deleted before the draw.
    if entry is None:
        entry = Entry(session=session, character_id=character.character_id)
    entry.user = user
    entry.character_name = character.character_name
    entry.wish = wish
    entry.save()
    return True


def due_sessions():
    return ExchangeSession.objects.filter(
        draw_status=ExchangeSession.DrawStatus.PENDING, closes_at__lte=timezone.now(),
    )


@transaction.atomic
def finalize_session(session_id):
    session = ExchangeSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None or session.draw_status != ExchangeSession.DrawStatus.PENDING or session.is_open:
        return False

    entries = list(session.entries.select_for_update().filter(user__isnull=False))
    if len(entries) < 2:
        session.draw_status = ExchangeSession.DrawStatus.TOO_FEW
    else:
        # A shuffled circle gives each pilot one distinct recipient and one giver.
        SystemRandom().shuffle(entries)
        for giver, recipient in zip(entries, [*entries[1:], entries[0]]):
            giver.santee_id = recipient.pk
        Entry.objects.bulk_update(entries, ["santee"])
        queue_discord_notifications(entries)
        session.draw_status = ExchangeSession.DrawStatus.MATCHED

    session.save(update_fields=["draw_status"])
    return True
