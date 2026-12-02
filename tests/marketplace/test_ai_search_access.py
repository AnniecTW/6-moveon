from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from marketplace import browse
from marketplace.models import ItemCategory, ItemType, Listing, User


@override_settings(LOCAL_LLM_ENABLED=False)
@patch("marketplace.browse.retrieve", side_effect=lambda query, candidates: [(c, .9) for c in candidates])
class AISearchAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seller = User.objects.create_user(username="seller", email="seller@example.com")
        kind = ItemType.objects.create(category=ItemCategory.objects.create(category_name="Furniture"),
                                       item_type_name="Lamp")
        for title in ("Oak bedside lamp", "Blue reading lamp"):
            Listing.objects.create(seller=seller, item_type=kind, title=title, listing_price="20.00",
                                   condition=Listing.Condition.GOOD, status=Listing.Status.ACTIVE,
                                   fulfillment_option=Listing.Fulfillment.PICKUP)
        cls.student = User.objects.create_user(username="student", email="student@illinois.edu",
                                               email_verified=True, email_verified_at=timezone.now())

    def setUp(self):
        cache.clear()

    def search(self, query="lamp"):
        return self.client.get(reverse("home"), {"q": query, "search_mode": "ai"})

    def test_signed_out_visitors_get_keyword_results_and_a_sign_in_hint(self, retrieve):
        response = self.search()
        retrieve.assert_not_called()
        self.assertEqual(response.context["ai_search_state"], "sign_in_required")
        self.assertEqual(len(response.context["listings"]), 2)
        self.assertContains(response, "Log in with your campus account to use AI search.")

    def test_campus_users_are_limited_per_window(self, retrieve):
        self.client.force_login(self.student)
        for _ in range(browse.MAX_AI_SEARCHES_PER_WINDOW):
            self.assertNotEqual(self.search().context["ai_search_state"], "rate_limited")
        response = self.search()
        self.assertEqual(response.context["ai_search_state"], "rate_limited")
        self.assertEqual(retrieve.call_count, browse.MAX_AI_SEARCHES_PER_WINDOW)
        self.assertEqual(len(response.context["listings"]), 2)

    def test_demo_routes_are_keyword_only(self, retrieve):
        self.client.force_login(self.student)
        for name in ("listing_manual", "listing_render", "listing_cbv_base", "listing_cbv_generic"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name), {"q": "lamp", "search_mode": "ai"})
                self.assertEqual(response.context["ai_search_state"], "")
                self.assertNotContains(response, "data-search-mode-toggle")
        retrieve.assert_not_called()
        for name in ("home", "listing-list-url"):
            self.assertContains(self.client.get(reverse(name)), "data-search-mode-toggle")
