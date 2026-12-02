from django.test import TestCase
from django.urls import reverse


class PrivacyPageTests(TestCase):
    def test_signed_out_visitors_can_read_it(self):
        page = self.client.get(reverse("privacy"))
        self.assertContains(page, "Privacy notice")
        self.assertContains(page, "https://cloud.google.com/vision/docs/data-usage")

    def test_footer_and_signup_form_link_to_it(self):
        url = reverse("privacy")
        self.assertContains(self.client.get(reverse("home")), f'href="{url}"')
        signup = self.client.get(reverse("account") + "?mode=signup")
        self.assertContains(signup, "By creating an account you agree to our")
        self.assertNotContains(self.client.get(reverse("account")), "you agree to our")
