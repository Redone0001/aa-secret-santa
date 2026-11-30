from datetime import timezone as datetime_timezone

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from allianceauth.impersonate.decorators import not_while_impersonating

from .discord import configured_guild_id
from .forms import ApplicationForm, SessionForm
from .models import Entry, ExchangeSession
from .permissions import MANAGE, can_access
from .services import due_sessions, finalize_session, main_character, save_application


@login_required
@never_cache
@require_safe
def index(request):
    if not can_access(request.user):
        raise PermissionDenied

    entries = Entry.objects.filter(session_id=OuterRef("pk"), user=request.user)
    sessions = ExchangeSession.objects.annotate(entered=Exists(entries))
    page = Paginator(sessions, 12).get_page(request.GET.get("page"))
    return render(request, "secret_santa/index.html", {"page": page})


@login_required
@not_while_impersonating
@permission_required(MANAGE, raise_exception=True)
@require_http_methods(["GET", "POST"])
def create_session(request):
    form = SessionForm(request.POST if request.method == "POST" else None)
    with timezone.override(datetime_timezone.utc):
        if request.method == "POST" and form.is_valid():
            form.save()
            messages.success(request, "Exchange created. Signups are open.")
            return redirect("secret_santa:index")

    return render(request, "secret_santa/create.html", {"form": form})


@login_required
@never_cache
@not_while_impersonating
@require_http_methods(["GET", "POST"])
def apply(request, session_id):
    if not can_access(request.user):
        raise PermissionDenied

    session = get_object_or_404(ExchangeSession, pk=session_id)
    if not session.is_open:
        messages.info(request, "Signups for this exchange have closed.")
        return redirect("secret_santa:index")

    entry = session.entries.filter(user=request.user).first()
    character = entry or main_character(request.user)
    form = ApplicationForm(request.POST if request.method == "POST" else None, instance=entry)
    if request.method == "POST" and form.is_valid():
        try:
            joined = save_application(session.pk, request.user, form.cleaned_data["wish"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            message = "You’ve joined the exchange." if joined else "Your gift wish has been updated."
            messages.success(request, message)
            return redirect("secret_santa:my_santee")

    context = {
        "form": form, "session": session, "entry": entry, "character": character,
        "discord_dm_enabled": bool(configured_guild_id()),
    }
    return render(request, "secret_santa/apply.html", context)


@login_required
@never_cache
@not_while_impersonating
@require_safe
def my_santee(request):
    if not can_access(request.user):
        raise PermissionDenied

    entries = Entry.objects.filter(user=request.user)
    # Keep the reveal available at the deadline even between scheduled Celery runs.
    for session_id in due_sessions().filter(pk__in=entries.values("session_id")).values_list("pk", flat=True):
        finalize_session(session_id)

    entries = entries.select_related("session", "santee").order_by("-session__closes_at", "-session_id")
    return render(request, "secret_santa/my_santee.html", {"entries": entries})
