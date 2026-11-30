from django import forms
from django.apps import apps
from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .models import DiscordSettings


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
