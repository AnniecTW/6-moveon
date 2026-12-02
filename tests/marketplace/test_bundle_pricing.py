from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from bundles.pricing import propose, still_valid, urgent_floor
from marketplace.forms import ListingCreateForm
from marketplace.models import ItemCategory, ItemType, Listing, User


class BundlePricingPolicyTests(SimpleTestCase):
    day = date(2026, 12, 1)

    def listing(self, **changes):
        data = dict(
            listing_price=Decimal("100.00"), original_listing_price=Decimal("100.00"),
            minimum_price=Decimal("50.00"), urgent_floor_percentage=None,
            bundle_eligible=True, sell_no_matter_what=False,
            move_out_date=None, bundle_discount_speed="MODERATE",
        )
        return SimpleNamespace(**(data | changes))

    def test_discount_without_benchmark_or_cap_and_at_normal_floor(self):
        listing = self.listing()
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("99.99"))
        listing.listing_price = Decimal("50.00")
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("50.00"))
        listing.listing_price = Decimal("40.00")
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("40.00"))
        self.assertEqual(propose(self.listing(minimum_price=Decimal("0")), day=self.day)[0], Decimal("99.99"))

    def test_curve_grows_toward_deadline_and_urgent_is_more_aggressive(self):
        listing = self.listing(move_out_date=self.day + timedelta(days=30))
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("99.99"))
        middle = propose(listing, day=self.day + timedelta(days=15))[0]
        self.assertEqual(middle, Decimal("87.50"))
        self.assertEqual(propose(listing, day=self.day + timedelta(days=30))[0], Decimal("50.00"))
        self.assertEqual(propose(listing, day=self.day + timedelta(days=60))[0], Decimal("50.00"))
        listing.sell_no_matter_what = True
        listing.urgent_floor_percentage = Decimal("20")
        self.assertLess(propose(listing, day=self.day + timedelta(days=15))[0], middle)

    def test_percentage_is_only_urgent_hard_stop_even_above_normal_minimum(self):
        listing = self.listing(listing_price=Decimal("21"), sell_no_matter_what=True,
                               urgent_floor_percentage=Decimal("20"), move_out_date=self.day)
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("20"))
        listing.minimum_price = Decimal("10")
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("20"))
        listing.listing_price = Decimal("20")
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("20"))

    def test_ineligible_missing_floor_and_legacy_consent(self):
        for changes in [dict(bundle_eligible=False), dict(minimum_price=None),
                        dict(listing_price=Decimal("50"), sell_no_matter_what=True)]:
            listing = self.listing(**changes)
            self.assertEqual(propose(listing, day=self.day)[0], listing.listing_price)

    def test_cents_never_cross_hard_stop_and_repeat_quotes_do_not_compound(self):
        self.assertEqual(urgent_floor(Decimal("10.01"), Decimal("15")), Decimal("1.51"))
        listing = self.listing(listing_price=Decimal("1.52"), original_listing_price=Decimal("10.01"),
            urgent_floor_percentage=Decimal("15"), sell_no_matter_what=True, move_out_date=self.day)
        first = propose(listing, day=self.day)
        self.assertEqual(first[0], Decimal("1.51"))
        self.assertEqual(first, propose(listing, day=self.day))

    def test_changed_floor_or_day_invalidates_quote(self):
        from unittest.mock import patch
        listing = self.listing(move_out_date=self.day + timedelta(days=10))
        with patch("bundles.pricing.timezone.localdate", return_value=self.day):
            price, details = propose(listing)
            item = SimpleNamespace(discount_calculation=details, listing_price_snapshot=listing.listing_price,
                                   proposed_bundle_price=price)
            self.assertTrue(still_valid(item, listing))
            listing.bundle_discount_speed = "AGGRESSIVE"
            self.assertFalse(still_valid(item, listing))
            listing.bundle_discount_speed = "MODERATE"
            listing.minimum_price = Decimal("60")
            self.assertFalse(still_valid(item, listing))
            listing.minimum_price = Decimal("50.00")
        with patch("bundles.pricing.timezone.localdate", return_value=self.day + timedelta(days=1)):
            self.assertFalse(still_valid(item, listing))
        item.discount_calculation = {}
        self.assertFalse(still_valid(item, listing))

    def test_speeds_order_discounts_and_all_reach_floor_at_deadline(self):
        for speed, midpoint in [("CONSERVATIVE", "93.75"), ("MODERATE", "87.50"), ("AGGRESSIVE", "75.00")]:
            listing = self.listing(bundle_discount_speed=speed, move_out_date=self.day + timedelta(days=15))
            self.assertEqual(propose(listing, day=self.day)[0], Decimal(midpoint))
            self.assertEqual(propose(listing, day=self.day + timedelta(days=15))[0], Decimal("50"))
            self.assertEqual(propose(listing, day=self.day - timedelta(days=30))[0], Decimal("99.99"))

    def test_room_is_based_on_current_marked_down_price(self):
        listing = self.listing(listing_price=Decimal("60"), minimum_price=Decimal("50"),
                               move_out_date=self.day + timedelta(days=15))
        self.assertEqual(propose(listing, day=self.day)[0], Decimal("57.50"))
        self.assertEqual(listing.listing_price, Decimal("60"))


class BundleFloorFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = ItemCategory.objects.create(category_name="Furniture")
        cls.kind = ItemType.objects.create(category=category, item_type_name="Desk")
        cls.seller = User.objects.create_user(username="floor-seller", email="floor@example.invalid")

    def data(self, **changes):
        return dict(title="Desk", listing_price="100", minimum_price="50", condition="GOOD",
                    item_type=self.kind.pk, fulfillment_pickup="on", bundle_eligible="on",
                    sell_no_matter_what="on", urgent_floor_choice="20") | changes

    def test_presets_custom_and_percentage_higher_than_normal_minimum(self):
        for choice, custom, expected in [("10", "", "10"), ("15", "", "15"),
                ("20", "", "20"), ("25", "", "25"), ("custom", "12.5", "12.5")]:
            form = ListingCreateForm(data=self.data(urgent_floor_choice=choice,
                urgent_floor_percentage=custom, minimum_price="5"))
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.instance.urgent_floor_percentage, Decimal(expected))

    def test_invalid_custom_and_missing_percentage(self):
        for value in ["0", "-1", "100.01", "", "NaN"]:
            form = ListingCreateForm(data=self.data(urgent_floor_choice="custom", urgent_floor_percentage=value))
            self.assertFalse(form.is_valid())
            self.assertIn("urgent_floor_percentage", form.errors)

    def test_speed_choices_and_default(self):
        for speed in Listing.BundleDiscountSpeed.values:
            form = ListingCreateForm(data=self.data(bundle_discount_speed=speed))
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.instance.bundle_discount_speed, speed)
        default_form = ListingCreateForm(data=self.data())
        self.assertTrue(default_form.is_valid(), default_form.errors)
        self.assertEqual(default_form.instance.bundle_discount_speed, "MODERATE")
        invalid_form = ListingCreateForm(data=self.data(bundle_discount_speed="INVALID"))
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("bundle_discount_speed", invalid_form.errors)

    def test_form_visibility_and_cap_removed(self):
        from django.template.loader import render_to_string
        for bundle in (False, True):
            for urgent in (False, True):
                form = ListingCreateForm(data=self.data(bundle_eligible="on" if bundle else "",
                    sell_no_matter_what="on" if urgent else ""))
                html = render_to_string("marketplace/listing_form.html", {"form": form, "csrf_token": "test"})
                self.assertEqual('data-bundle-speed-panel hidden' in html, not bundle)
                self.assertEqual('data-urgent-floor-panel hidden' in html, not (bundle and urgent))
                self.assertNotIn('id_bundle_discount_cap', html)
                self.assertLess(html.index('id_bundle_eligible'), html.index('data-bundle-speed-panel'))
                self.assertLess(html.index('id_sell_no_matter_what'), html.index('data-urgent-floor-panel'))

    def test_existing_seed_commands_fill_profiles_once_and_preserve_edits(self):
        from io import StringIO
        from django.core.management import call_command
        commands = ("seed_demo_data", "seed_featured_bundles", "seed_bundle_inventory")
        for command in commands:
            call_command(command, stdout=StringIO())
        profiles = Listing.objects.filter(valuation_metadata__bundle_demo_pricing="room-v4")
        self.assertEqual(profiles.count(), 43)
        self.assertEqual(set(profiles.values_list("bundle_discount_speed", flat=True)), set(Listing.BundleDiscountSpeed.values))
        self.assertTrue(profiles.filter(sell_no_matter_what=True, urgent_floor_percentage__isnull=False).exists())
        self.assertTrue(profiles.filter(sell_no_matter_what=False).exists())
        self.assertFalse(profiles.filter(minimum_price__isnull=True).exists())
        before = list(profiles.order_by("pk").values_list("pk", "move_out_date", "bundle_discount_speed", "urgent_floor_percentage"))
        for command in commands:
            call_command(command, stdout=StringIO())
        self.assertEqual(before, list(profiles.order_by("pk").values_list("pk", "move_out_date", "bundle_discount_speed", "urgent_floor_percentage")))
        listing = profiles.first()
        listing.bundle_discount_speed = "AGGRESSIVE"
        listing.minimum_price = Decimal("1")
        listing.save()
        from marketplace.demo_bundle_pricing import seed_bundle_pricing
        self.assertFalse(seed_bundle_pricing(listing))
        listing.refresh_from_db()
        self.assertEqual(listing.minimum_price, Decimal("1"))
        self.assertEqual(listing.bundle_discount_speed, "AGGRESSIVE")

    def test_original_price_cannot_be_rebased_by_edit_or_markdown(self):
        listing = Listing.objects.create(seller=self.seller, item_type=self.kind,
            title="Desk", listing_price=100, condition="GOOD", fulfillment_option="PICKUP")
        self.assertEqual(listing.original_listing_price, 100)
        listing.listing_price = Decimal("60")
        listing.original_listing_price = Decimal("60")
        listing.save()
        listing.refresh_from_db()
        self.assertEqual(listing.original_listing_price, 100)
        form = ListingCreateForm(instance=listing, data=self.data(listing_price="60", bundle_discount_speed="AGGRESSIVE"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["urgent_minimum_price"], Decimal("20"))
        saved = form.save()
        saved.refresh_from_db()
        self.assertEqual(saved.original_listing_price, Decimal("100"))
        self.assertEqual(saved.urgent_floor_percentage, Decimal("20"))
        self.assertEqual(saved.urgent_minimum_price, Decimal("20"))
        self.assertEqual(saved.bundle_discount_speed, "AGGRESSIVE")
