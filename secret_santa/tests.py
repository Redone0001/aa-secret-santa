import json
from datetime import timedelta, timezone as datetime_timezone
from unittest import skipUnless
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests import Response

from allianceauth.eveonline.models import EveCharacter

from .discord import BACKOFF_KEY, configured_guild_id
from .models import DiscordNotification, DiscordSettings, Entry, ExchangeSession
from .permissions import ACCESS, MANAGE
from .tasks import finalize_due_sessions, send_discord_notification


class SecretSantaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = cls.pilot("manager", 100001, MANAGE)
        cls.first = cls.pilot("pilot-one", 100002, ACCESS)
        cls.second = cls.pilot("pilot-two", 100003, ACCESS)
        cls.third = cls.pilot("pilot-three", 100004, ACCESS)
        cls.outsider = cls.pilot("outsider", 100005)
        cls.exchange = ExchangeSession.objects.create(
            title="Yoiul Gift Exchange", closes_at=timezone.now() + timedelta(days=1),
        )

    @staticmethod
    def pilot(name, character_id, permission=None):
        user = get_user_model().objects.create_user(username=name)
        character = EveCharacter.objects.create(
            character_id=character_id, character_name=name.title(), corporation_id=98000001,
        )
        profile = user.profile
        # Seed the Auth identity without triggering unrelated service synchronization.
        type(profile).objects.filter(pk=profile.pk).update(main_character=character)
        profile.main_character = character
        if permission:
            user.user_permissions.add(Permission.objects.get(
                content_type__app_label="secret_santa", codename=permission.split(".")[1],
            ))
        return user

    def apply_as(self, user, wish=""):
        self.client.force_login(user)
        return self.client.post(reverse("secret_santa:apply", args=[self.exchange.pk]), {"wish": wish})

    def test_manager_creates_exchange_with_utc_deadline(self):
        url = reverse("secret_santa:create_session")
        self.client.force_login(self.first)
        self.assertEqual(self.client.post(url, {}).status_code, 403)

        self.client.force_login(self.manager)
        self.assertContains(self.client.get(url), 'type="datetime-local"')
        deadline = (timezone.now() + timedelta(days=2)).replace(second=0, microsecond=0)
        deadline = deadline.astimezone(datetime_timezone.utc)
        response = self.client.post(url, {
            "title": "Holiday Convoy", "closes_at": deadline.strftime("%Y-%m-%dT%H:%M"),
            "details": "Deliver in Jita.",
        })
        self.assertRedirects(response, reverse("secret_santa:index"))
        self.assertEqual(ExchangeSession.objects.get(title="Holiday Convoy").closes_at, deadline)

    def test_only_eligible_pilots_can_open_exchange_pages(self):
        index = reverse("secret_santa:index")
        self.assertEqual(self.client.get(index).status_code, 302)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(index).status_code, 403)
        self.assertEqual(self.client.get(reverse("secret_santa:my_santee")).status_code, 403)
        response = self.apply_as(self.outsider, "Unauthorized wish")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Entry.objects.exists())

    def test_application_wish_can_be_edited_up_to_deadline(self):
        santee_url = reverse("secret_santa:my_santee")
        self.assertRedirects(self.apply_as(self.first, "Tristan"), santee_url)
        self.assertRedirects(self.apply_as(self.first, "Comet"), santee_url)

        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            self.assertRedirects(self.apply_as(self.first, "Too late"), reverse("secret_santa:index"))

        entry = self.exchange.entries.get()
        self.assertEqual(entry.wish, "Comet")
        self.assertEqual(entry.character_id, self.first.profile.main_character.character_id)

    def test_application_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.first)
        url = reverse("secret_santa:apply", args=[self.exchange.pk])
        self.assertEqual(client.post(url, {"wish": "Tristan"}).status_code, 403)
        self.assertFalse(Entry.objects.exists())

    def test_reveal_is_private_at_the_deadline_and_escapes_wish(self):
        self.apply_as(self.first, "First pilot's wish")
        self.apply_as(self.second, "Second pilot's <script>alert(1)</script>")
        self.client.force_login(self.first)
        url = reverse("secret_santa:my_santee")

        finalize_due_sessions()
        response = self.client.get(url)
        self.assertContains(response, "Awaiting draw")
        self.assertNotContains(response, "Second pilot")
        self.assertFalse(self.exchange.entries.filter(santee__isnull=False).exists())

        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            response = self.client.get(url)
            self.assertContains(response, "Pilot-Two")
            self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
            self.assertNotContains(response, "<script>alert(1)</script>")
            self.assertNotContains(response, "First pilot&#x27;s wish")
            self.assertIn("no-store", response.headers["Cache-Control"])

            self.client.force_login(self.manager)
            self.assertNotContains(self.client.get(url), "Second pilot")

    def test_scheduled_draw_assigns_unique_recipients_and_is_idempotent(self):
        for pilot in (self.first, self.second, self.third):
            self.apply_as(pilot)

        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            finalize_due_sessions()
            assignments = dict(self.exchange.entries.values_list("pk", "santee_id"))
            self.assertEqual(set(assignments), set(assignments.values()))
            self.assertTrue(all(giver != receiver for giver, receiver in assignments.items()))
            finalize_due_sessions()

        self.assertEqual(assignments, dict(self.exchange.entries.values_list("pk", "santee_id")))
        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.draw_status, ExchangeSession.DrawStatus.MATCHED)

    def test_exchange_with_one_pilot_closes_without_assignment(self):
        self.apply_as(self.first)
        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            response = self.client.get(reverse("secret_santa:my_santee"))
        self.assertContains(response, "needed at least two pilots")
        self.assertIsNone(self.exchange.entries.get().santee)

    def test_impersonation_cannot_read_private_assignment(self):
        self.apply_as(self.first)
        self.apply_as(self.second)
        self.client.force_login(self.first)
        session = self.client.session
        session["hijack_history"] = [self.manager.pk]
        session.save()

        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            response = self.client.get(reverse("secret_santa:my_santee"))
        self.assertRedirects(response, reverse("authentication:dashboard"), fetch_redirect_response=False)
        self.assertFalse(self.exchange.entries.filter(santee__isnull=False).exists())

    def test_admin_roster_filters_registrations_without_exposing_wishes(self):
        other_exchange = ExchangeSession.objects.create(
            title="Winter Convoy", closes_at=self.exchange.closes_at,
        )
        for pilot, exchange in (
            (self.first, self.exchange), (self.second, self.exchange), (self.third, other_exchange),
        ):
            character = pilot.profile.main_character
            Entry.objects.create(
                user=pilot, session=exchange, character_id=character.character_id,
                character_name=character.character_name, wish="A private Navy Comet wish",
            )
        Entry.objects.create(session=self.exchange, character_id=222222, character_name="Former Pilot")

        roster_url = reverse("admin:secret_santa_entry_changelist")
        viewer = get_user_model().objects.create_user(username="roster-viewer", is_staff=True)
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(roster_url).status_code, 403)
        viewer.user_permissions.add(Permission.objects.get(content_type__app_label="secret_santa", codename="view_entry"))

        roster = self.client.get(roster_url, {"session__id__exact": self.exchange.pk})
        self.assertContains(roster, "Pilot-One")
        self.assertContains(roster, "Pilot-Two")
        self.assertNotContains(roster, "Pilot-Three")
        self.assertNotContains(roster, "Former Pilot")
        self.assertNotContains(roster, "A private Navy Comet wish")
        self.assertEqual(roster.context["cl"].result_count, 2)
        self.assertEqual(self.client.get(roster_url, {"wish__icontains": "Comet"}).status_code, 400)
        self.assertEqual(self.client.get(roster_url, {"santee__isnull": True}).status_code, 400)

        entry = self.exchange.entries.get(user=self.first)
        detail_url = reverse("admin:secret_santa_entry_change", args=[entry.pk])
        detail = self.client.get(detail_url)
        self.assertContains(detail, "Pilot-One")
        self.assertNotContains(detail, "A private Navy Comet wish")

        admin = get_user_model().objects.create_superuser(username="roster-admin")
        self.client.force_login(admin)
        self.assertEqual(self.client.post(detail_url, {"wish": "Changed"}).status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.wish, "A private Navy Comet wish")


@skipUnless(apps.is_installed("aadiscordmultiverse"), "Discord Multiverse is optional")
@override_settings(DISCORD_BOT_TOKEN="test-token", SITE_URL="https://auth.example.test/")
class SecretSantaDiscordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(username="santa-admin")
        cls.first = SecretSantaTests.pilot("pilot-one", 100002, ACCESS)
        cls.second = SecretSantaTests.pilot("pilot-two", 100003, ACCESS)
        cls.exchange = ExchangeSession.objects.create(
            title="Yoiul Gift Exchange", closes_at=timezone.now() + timedelta(days=1),
        )
        for user, wish in [(cls.first, "Private Tristan wish"), (cls.second, "Private Comet wish")]:
            cls.exchange.entries.create(
                user=user, character_id=user.profile.main_character.character_id,
                character_name=user.profile.main_character.character_name, wish=wish,
            )
        guild_model = apps.get_model("aadiscordmultiverse", "DiscordManagedServer")
        guild_model.objects.bulk_create([
            guild_model(guild_id=55, server_name="North Fleet"),
            guild_model(guild_id=66, server_name="South Fleet"),
        ])
        DiscordSettings.objects.update_or_create(
            pk=DiscordSettings.singleton_instance_id, defaults={"guild_id": 55},
        )

    def setUp(self):
        cache.delete(BACKOFF_KEY)
        self.addCleanup(cache.delete, BACKOFF_KEY)

    def link(self, user, uid, guild_id=55):
        return apps.get_model("aadiscordmultiverse", "MultiDiscordUser").objects.create(
            guild_id=guild_id, user=user, uid=uid,
        )

    @staticmethod
    def response(payload, status=200):
        response = Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        return response

    def test_admin_selects_a_managed_server_and_can_disable_dms(self):
        url = reverse("admin:secret_santa_discordsettings_change", args=[DiscordSettings.singleton_instance_id])
        staff = get_user_model().objects.create_user(username="staff", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(url, {"guild_id": "66"}).status_code, 403)

        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), "South Fleet (66)")
        self.assertContains(self.client.post(url, {"guild_id": "99"}), "Select a valid choice")
        self.assertEqual(configured_guild_id(), 55)

        with self.settings(SECRET_SANTA_DISCORD_GUILD_ID=55):
            self.assertEqual(self.client.post(url, {"guild_id": "66"}).status_code, 302)
            self.assertEqual(configured_guild_id(), 66)
            self.assertEqual(self.client.post(url, {"guild_id": ""}).status_code, 302)
            self.assertIsNone(configured_guild_id())

        with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
            finalize_due_sessions()
        self.assertFalse(DiscordNotification.objects.exists())
        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.draw_status, ExchangeSession.DrawStatus.MATCHED)

    def test_test_dm_uses_the_saved_server_and_current_admin(self):
        self.link(self.admin, 101)
        self.link(self.admin, 303, guild_id=66)
        self.link(self.first, 202)
        settings_url = reverse("admin:secret_santa_discordsettings_change", args=[DiscordSettings.singleton_instance_id])
        test_url = reverse("admin:secret_santa_discordsettings_test_dm")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        page = client.get(settings_url)
        self.assertContains(page, "Send test DM")
        self.assertContains(page, f'action="{test_url}"')
        token = client.cookies[settings.CSRF_COOKIE_NAME].value

        channel = self.response({"id": "9101", "type": 1, "recipients": [{"id": "101"}]})
        with patch("secret_santa.discord.requests.post", side_effect=[channel, self.response({"id": "345"})]) as post:
            self.assertEqual(client.get(test_url).status_code, 405)
            self.assertEqual(client.post(test_url).status_code, 403)
            post.assert_not_called()
            result = client.post(test_url, {
                "csrfmiddlewaretoken": token, "guild_id": "66", "recipient_id": "202",
            }, follow=True)

        self.assertContains(result, "Test DM sent to your linked Discord account.")
        self.assertEqual(post.call_count, 2)
        channel_request, message_request = post.call_args_list
        self.assertEqual(channel_request.kwargs["json"], {"recipient_id": "101"})
        self.assertEqual(message_request.args[0], "https://discord.com/api/v10/channels/9101/messages")
        self.assertIn("Secret Santa test DM", message_request.kwargs["json"]["content"])
        self.assertNotIn(self.exchange.title, message_request.kwargs["json"]["content"])
        self.assertFalse(DiscordNotification.objects.exists())
        self.assertFalse(self.exchange.entries.filter(santee__isnull=False).exists())

    def test_test_dm_requires_change_permission_and_the_admins_own_session(self):
        staff = get_user_model().objects.create_user(username="view-staff", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label="secret_santa", codename="view_discordsettings",
        ))
        settings_url = reverse("admin:secret_santa_discordsettings_change", args=[DiscordSettings.singleton_instance_id])
        test_url = reverse("admin:secret_santa_discordsettings_test_dm")
        self.client.force_login(staff)
        self.link(staff, 101)

        with patch("secret_santa.discord.requests.post") as post:
            self.assertNotContains(self.client.get(settings_url), "Send test DM")
            self.assertEqual(self.client.post(test_url).status_code, 403)
            staff.user_permissions.add(Permission.objects.get(
                content_type__app_label="secret_santa", codename="change_discordsettings",
            ))
            session = self.client.session
            session["hijack_history"] = [self.admin.pk]
            session.save()
            self.assertNotContains(self.client.get(settings_url), "Send test DM")
            self.assertEqual(self.client.post(test_url).status_code, 403)
            post.assert_not_called()

    def test_test_dm_reports_missing_link_and_closed_dms(self):
        test_url = reverse("admin:secret_santa_discordsettings_test_dm")
        self.client.force_login(self.admin)
        with patch("secret_santa.discord.requests.post", return_value=self.response({}, status=403)) as post:
            self.assertContains(self.client.post(test_url, follow=True), "Link your Discord account")
            post.assert_not_called()

            self.link(self.admin, 101)
            self.assertContains(self.client.post(test_url, follow=True), "Check that you share a server with the bot")
            post.assert_called_once()

    def test_deadline_dispatch_uses_the_selected_guild_and_sends_each_name_once(self):
        self.link(self.first, 101)
        self.link(self.second, 202)
        self.link(self.first, 303, guild_id=66)
        endpoint = "https://discord.com/api/v10/"

        def discord_post(url, **kwargs):
            if url == f"{endpoint}users/@me/channels":
                recipient_id = kwargs["json"]["recipient_id"]
                return self.response({"id": f"9{recipient_id}", "type": 1, "recipients": [{"id": recipient_id}]})
            return self.response({"id": "345"})

        with patch.object(send_discord_notification, "delay") as enqueue:
            finalize_due_sessions()
            enqueue.assert_not_called()
            with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
                finalize_due_sessions()
                finalize_due_sessions()
            self.assertEqual(enqueue.call_count, 2)

        with patch("secret_santa.discord.requests.post", side_effect=discord_post) as post:
            for call in enqueue.call_args_list:
                send_discord_notification(*call.args)
                send_discord_notification(*call.args)

        sent = {
            call.args[0]: call.kwargs["json"]
            for call in post.call_args_list if call.args[0].endswith("/messages")
        }
        self.assertEqual(post.call_count, 4)
        self.assertIn("Pilot-Two", sent[f"{endpoint}channels/9101/messages"]["content"])
        self.assertIn("Pilot-One", sent[f"{endpoint}channels/9202/messages"]["content"])
        for payload in sent.values():
            self.assertNotIn("Private", payload["content"])
            self.assertIn("https://auth.example.test/secret-santa/my-secret-santee/", payload["content"])
            self.assertEqual(payload["allowed_mentions"], {"parse": []})
            self.assertTrue(payload["enforce_nonce"])
        self.assertEqual(DiscordNotification.objects.filter(status=DiscordNotification.Status.SENT).count(), 2)

    def test_dashboard_draw_queues_delivery_for_the_worker(self):
        self.client.force_login(self.first)
        with patch.object(send_discord_notification, "delay") as enqueue:
            with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
                response = self.client.get(reverse("secret_santa:my_santee"))
                self.assertContains(response, "Private Comet wish")
                enqueue.assert_not_called()
                finalize_due_sessions()
                self.assertEqual(enqueue.call_count, 2)

    def test_discord_rate_limit_postpones_the_queue_until_retry_after(self):
        self.link(self.first, 101)
        deadline = self.exchange.closes_at
        with patch.object(send_discord_notification, "delay"):
            with patch("secret_santa.services.timezone.now", return_value=deadline):
                finalize_due_sessions()
        delivery = DiscordNotification.objects.get(entry__user=self.first)
        other_delivery = DiscordNotification.objects.get(entry__user=self.second)
        response = self.response({"retry_after": 120.5}, status=429)
        with patch("secret_santa.services.timezone.now", return_value=deadline):
            with patch("secret_santa.discord.requests.post", return_value=response) as post:
                send_discord_notification(delivery.pk, delivery.next_attempt_at.isoformat())
                send_discord_notification(other_delivery.pk, other_delivery.next_attempt_at.isoformat())
            self.assertEqual(post.call_count, 1)

        retry_at = deadline + timedelta(seconds=121)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, DiscordNotification.Status.PENDING)
        self.assertEqual(delivery.attempts, 0)
        self.assertEqual(delivery.next_attempt_at, retry_at)
        with patch.object(send_discord_notification, "delay") as enqueue:
            with patch("secret_santa.services.timezone.now", return_value=retry_at - timedelta(seconds=1)):
                finalize_due_sessions()
                enqueue.assert_not_called()
            with patch("secret_santa.services.timezone.now", return_value=retry_at):
                finalize_due_sessions()
                self.assertEqual(enqueue.call_count, 2)

    def test_closed_dms_and_unlinked_pilots_keep_their_auth_assignments(self):
        self.link(self.first, 101)
        self.link(self.second, 202, guild_id=66)
        with patch.object(send_discord_notification, "delay") as enqueue:
            with patch("secret_santa.services.timezone.now", return_value=self.exchange.closes_at):
                finalize_due_sessions()
        with patch("secret_santa.discord.requests.post", return_value=self.response({}, status=403)) as post:
            for call in enqueue.call_args_list:
                send_discord_notification(*call.args)
            self.assertEqual(post.call_count, 1)

        self.assertEqual(DiscordNotification.objects.filter(status=DiscordNotification.Status.SKIPPED).count(), 2)
        self.client.force_login(self.first)
        self.assertContains(self.client.get(reverse("secret_santa:my_santee")), "Private Comet wish")
