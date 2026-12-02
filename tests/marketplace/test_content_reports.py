import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from marketplace.models import ContentReport, ItemCategory, ItemType, Listing
from messaging.models import Conversation, Message


class ReportFixtures(TestCase):
    def setUp(self):
        users = get_user_model().objects
        verified = {"email_verified": True, "email_verified_at": timezone.now()}
        self.seller = users.create_user(username="seller", email="seller@illinois.edu", **verified)
        self.buyer = users.create_user(username="buyer", email="buyer@illinois.edu", **verified)
        self.outsider = users.create_user(username="outsider", email="out@illinois.edu", **verified)
        kind = ItemType.objects.create(category=ItemCategory.objects.create(category_name="Furniture"),
                                       item_type_name="Desk")
        self.listing = Listing.objects.create(
            seller=self.seller, item_type=kind, title="Oak desk", listing_price="20.00",
            condition=Listing.Condition.GOOD, status=Listing.Status.ACTIVE,
            fulfillment_option=Listing.Fulfillment.PICKUP,
        )
        conversation = Conversation.objects.create(listing=self.listing, buyer=self.buyer,
                                                   seller=self.seller)
        self.message = Message.objects.create(conversation=conversation, sender=self.seller,
                                              body_text="Pay me outside the app first.")


class ContentReportTests(ReportFixtures):
    def report(self, user, route, target, **data):
        self.client.force_login(user)
        return self.client.post(reverse(route, args=[target]), json.dumps(data),
                                content_type="application/json")

    def test_listing_report_is_saved_once_with_a_snapshot(self):
        response = self.report(self.buyer, "report_listing", self.listing.pk,
                               reason="scam", details="  Asks for a deposit  ")
        self.assertEqual(response.status_code, 201)
        report = ContentReport.objects.get()
        self.assertEqual((report.listing, report.snapshot, report.details, report.status),
                         (self.listing, "Oak desk", "Asks for a deposit", "open"))
        again = self.report(self.buyer, "report_listing", self.listing.pk, reason="spam")
        self.assertTrue(again.json()["alreadyReported"])
        self.assertEqual(ContentReport.objects.count(), 1)

    def test_message_report_is_limited_to_the_other_participant(self):
        self.assertEqual(self.report(self.buyer, "report_message", self.message.pk,
                                     reason="harassment").status_code, 201)
        self.assertEqual(ContentReport.objects.get().snapshot, "Pay me outside the app first.")
        self.assertEqual(self.report(self.outsider, "report_message", self.message.pk,
                                     reason="spam").status_code, 404)
        self.assertEqual(self.report(self.seller, "report_message", self.message.pk,
                                     reason="spam").status_code, 403)

    def test_own_listing_and_bad_input_are_rejected(self):
        self.assertEqual(self.report(self.seller, "report_listing", self.listing.pk,
                                     reason="scam").status_code, 403)
        # Harassment is a message reason, not a listing reason.
        self.assertEqual(self.report(self.buyer, "report_listing", self.listing.pk,
                                     reason="harassment").status_code, 400)
        self.assertEqual(self.report(self.buyer, "report_listing", self.listing.pk,
                                     reason="scam", details="x" * 501).status_code, 400)
        self.assertFalse(ContentReport.objects.exists())

    def test_report_survives_deleting_the_listing(self):
        self.report(self.buyer, "report_listing", self.listing.pk, reason="prohibited")
        self.listing.delete()
        report = ContentReport.objects.get()
        self.assertIsNone(report.listing)
        self.assertEqual(report.snapshot, "Oak desk")

    def test_signed_out_users_get_json_401(self):
        response = self.client.post(reverse("report_listing", args=[self.listing.pk]),
                                    json.dumps({"reason": "scam"}), content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_report_button_shows_only_to_other_campus_users(self):
        url = reverse("listing-detail-url", args=[self.listing.pk])
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(url), "Report listing")
        self.client.force_login(self.seller)
        self.assertNotContains(self.client.get(url), "Report listing")
        self.client.logout()
        self.assertNotContains(self.client.get(url), "Report listing")


class ReportAdminActionTests(ReportFixtures):
    def setUp(self):
        super().setUp()
        self.staff = get_user_model().objects.create_superuser(
            username="staff", email="staff@illinois.edu", password="pw")
        self.listing_report = ContentReport.objects.create(
            reporter=self.buyer, listing=self.listing, reason="scam", snapshot="Oak desk")
        self.message_report = ContentReport.objects.create(
            reporter=self.buyer, message=self.message, reason="harassment", snapshot="Pay me")
        self.client.force_login(self.staff)

    def run_action(self, action, *reports):
        return self.client.post(reverse("admin:marketplace_contentreport_changelist"), {
            "action": action, "_selected_action": [report.pk for report in reports],
        }, follow=True)

    def test_take_down_hides_the_listing_and_resolves_the_report(self):
        self.run_action("take_down_listings", self.listing_report, self.message_report)
        self.listing.refresh_from_db()
        self.listing_report.refresh_from_db()
        self.message_report.refresh_from_db()
        self.assertEqual(self.listing.status, Listing.Status.INACTIVE)
        self.assertEqual(self.listing_report.status, "resolved")
        self.assertEqual(self.message_report.status, "open")

    def test_suspend_blocks_the_user_and_hides_their_listings(self):
        self.run_action("suspend_users", self.message_report)
        self.seller.refresh_from_db()
        self.listing.refresh_from_db()
        self.message_report.refresh_from_db()
        self.assertEqual(self.seller.account_status, "SUSPENDED")
        self.assertEqual(self.listing.status, Listing.Status.INACTIVE)
        self.assertEqual(self.message_report.status, "resolved")
        # An existing session stops working on the next request.
        self.client.force_login(self.seller)
        self.assertEqual(self.client.get(reverse("messages")).status_code, 302)

    def test_staff_are_never_suspended(self):
        self.seller.is_staff = True
        self.seller.save()
        self.run_action("suspend_users", self.listing_report)
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.account_status, "ACTIVE")

    def test_report_page_links_to_listing_and_user(self):
        page = self.client.get(reverse("admin:marketplace_contentreport_change",
                                       args=[self.message_report.pk]))
        self.assertContains(page, reverse("admin:marketplace_user_change", args=[self.seller.pk]))


class SuspendedLoginTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="jamie", email="jamie@illinois.edu", password="right-pass-123",
            email_verified=True, email_verified_at=timezone.now(),
            account_status="SUSPENDED")

    def log_in(self, password):
        return self.client.post(reverse("account"), {"mode": "login", "username": "jamie",
                                                     "password": password})

    def test_correct_password_says_the_account_is_suspended(self):
        page = self.log_in("right-pass-123")
        self.assertContains(page, "This account has been suspended.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_password_does_not_reveal_the_suspension(self):
        page = self.log_in("wrong-pass")
        self.assertNotContains(page, "suspended")
        self.assertContains(page, "Please enter a correct username")
