from django import forms
from django.utils import timezone

from .models import Entry, ExchangeSession


class SessionForm(forms.ModelForm):
    class Meta:
        model = ExchangeSession
        fields = ["title", "closes_at", "details"]
        labels = {"closes_at": "Signup deadline", "details": "Exchange details (optional)"}
        help_texts = {
            "closes_at": "Enter the deadline in EVE time (UTC). Signups open as soon as you create the exchange.",
            "details": "Share a gift budget, delivery instructions, or other rules for your pilots.",
        }
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "New Eden Secret Santa"}),
            "closes_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "details": forms.Textarea(attrs={"rows": 4}),
        }

    def clean_closes_at(self):
        closes_at = self.cleaned_data["closes_at"]
        if closes_at <= timezone.now():
            raise forms.ValidationError("Choose a signup deadline in the future.")
        return closes_at


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Entry
        fields = ["wish"]
        labels = {"wish": "Your gift wish (optional)"}
        help_texts = {"wish": "Only your assigned Secret Santa will see this note after the draw."}
        widgets = {
            "wish": forms.Textarea(attrs={
                "rows": 5,
                "placeholder": "A ship, a SKIN, or a surprise delivered to your home station…",
            }),
        }
