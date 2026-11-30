from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect
from django.urls import path
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_POST
from solo import settings as solo_settings
from solo.admin import SingletonModelAdmin

from allianceauth.impersonate.utils import is_impersonating

from .discord import send_test_dm
from .models import DiscordSettings, Entry


@admin.register(Entry)
class RegistrationAdmin(admin.ModelAdmin):
    fields = ("character_name", "session")
    readonly_fields = fields
    list_display = fields
    list_display_links = None
    list_filter = ("session",)
    search_fields = ("character_name",)
    ordering = ("-session__closes_at", "character_name", "pk")
    actions = None

    def changelist_view(self, request, extra_context=None):
        context = {**(extra_context or {}), "title": "Registered pilots"}
        return super().changelist_view(request, extra_context=context)

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .filter(user__isnull=False)
            .select_related("session")
            .only("character_name", "session__title")
        )

    def lookup_allowed(self, lookup, value, request=None):
        # Django admin can otherwise filter on fields that the roster does not display.
        return lookup == "session__id__exact"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class DiscordSettingsForm(forms.ModelForm):
    guild_id = forms.TypedChoiceField(
        label="Discord server",
        required=False,
        coerce=int,
        empty_value=None,
        help_text="Choose a server managed by Discord Multiverse. Select Disabled to turn off assignment DMs.",
    )

    class Meta:
        model = DiscordSettings
        fields = ["guild_id"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = {"": "Disabled"}
        if apps.is_installed("aadiscordmultiverse"):
            guilds = apps.get_model("aadiscordmultiverse", "DiscordManagedServer")
            for guild_id, name in guilds.objects.order_by("server_name", "pk").values_list("pk", "server_name"):
                choices[guild_id] = f"{name or 'Discord server'} ({guild_id})"
        else:
            self.fields["guild_id"].help_text = "Install and configure Discord Multiverse to select a server."

        guild_id = self.instance.guild_id
        if guild_id is not None and guild_id not in choices:
            choices[guild_id] = f"Unavailable server ({guild_id})"
        self.fields["guild_id"].choices = choices


@admin.register(DiscordSettings)
class DiscordSettingsAdmin(SingletonModelAdmin):
    form = DiscordSettingsForm
    change_form_template = "secret_santa/discord_settings_admin.html"

    def change_view(self, request, object_id, form_url="", extra_context=None):
        context = {**(extra_context or {}), "show_test_dm": not is_impersonating(request)}
        return super().change_view(request, object_id, form_url, context)

    def get_urls(self):
        return [
            path(
                "test-dm/", self.admin_site.admin_view(self.test_dm),
                name="secret_santa_discordsettings_test_dm",
            ),
        ] + super().get_urls()

    @method_decorator(require_POST)
    def test_dm(self, request):
        if not self.has_change_permission(request) or is_impersonating(request):
            raise PermissionDenied

        try:
            send_test_dm(request.user.pk)
        except ValidationError as error:
            self.message_user(request, error.messages[0], level=messages.ERROR)
        else:
            self.message_user(request, "Test DM sent to your linked Discord account.", level=messages.SUCCESS)

        if solo_settings.SOLO_ADMIN_SKIP_OBJECT_LIST_PAGE:
            return redirect("admin:secret_santa_discordsettings_change")
        return redirect("admin:secret_santa_discordsettings_change", self.singleton_instance_id)
