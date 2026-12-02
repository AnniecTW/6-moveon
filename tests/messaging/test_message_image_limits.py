import io
import shutil
from datetime import timedelta
from pathlib import Path
from tempfile import mkdtemp

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from marketplace.models import ItemCategory, ItemType, Listing
from messaging import api
from messaging.models import Conversation, Message, MessageImage


def jpeg():
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "#718e70").save(output, "JPEG")
    return output.getvalue()


class MessageImageTests(TestCase):
    def setUp(self):
        media_root = Path(mkdtemp(prefix="moveon-message-images-"))
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media_root)
        override.enable()
        self.addCleanup(override.disable)
        users = get_user_model().objects
        verified = {"email_verified": True, "email_verified_at": timezone.now()}
        self.seller = users.create_user(username="seller", email="seller@illinois.edu", **verified)
        self.buyer = users.create_user(username="buyer", email="buyer@illinois.edu", **verified)
        kind = ItemType.objects.create(category=ItemCategory.objects.create(category_name="Furniture"),
                                       item_type_name="Desk")
        listing = Listing.objects.create(seller=self.seller, item_type=kind, title="Desk",
                                         listing_price="10.00", condition=Listing.Condition.GOOD,
                                         status=Listing.Status.ACTIVE,
                                         fulfillment_option=Listing.Fulfillment.PICKUP)
        self.conversation = Conversation.objects.create(listing=listing, buyer=self.buyer,
                                                        seller=self.seller)

    def add_unsent(self, count, age=timedelta(0)):
        images = []
        for _ in range(count):
            image = MessageImage(conversation=self.conversation, uploader=self.buyer,
                                 content_type="image/jpeg")
            image.file.save("old.jpg", ContentFile(jpeg()), save=False)
            image.save()
            images.append(image)
        MessageImage.objects.filter(pk__in=[i.pk for i in images]).update(
            created_at=timezone.now() - age)
        return images

    def upload(self):
        self.client.force_login(self.buyer)
        return self.client.post(reverse("messaging_upload"), {
            "conversationId": self.conversation.pk,
            "file": SimpleUploadedFile("new.jpg", jpeg()),
        })

    def test_full_cap_of_recent_uploads_refuses_new_ones(self):
        self.add_unsent(api.MAX_UNSENT_IMAGES)
        response = self.upload()
        self.assertEqual(response.status_code, 429)
        self.assertIn("too many unsent images", response.json()["error"])

    def test_day_old_unsent_uploads_make_room(self):
        old = self.add_unsent(api.MAX_UNSENT_IMAGES - 1, age=timedelta(hours=25))
        self.add_unsent(1)
        old_file = Path(old[0].file.path)
        self.assertEqual(self.upload().status_code, 201)
        self.assertEqual(MessageImage.objects.count(), 2)
        self.assertFalse(old_file.exists())

    def test_sent_images_do_not_count(self):
        message = Message.objects.create(conversation=self.conversation, sender=self.buyer,
                                         body_text="photos")
        for image in self.add_unsent(api.MAX_UNSENT_IMAGES):
            image.message = message
            image.save()
        self.assertEqual(self.upload().status_code, 201)

    def test_staff_see_message_images_in_the_admin(self):
        image = self.add_unsent(1)[0]
        message = Message.objects.create(conversation=self.conversation, sender=self.buyer,
                                         body_text="look")
        image.message = message
        image.save()
        staff = get_user_model().objects.create_superuser(
            username="staff", email="staff@illinois.edu", password="pw")
        self.client.force_login(staff)
        file_url = reverse("admin:messaging_messageimage_file", args=[image.pk])
        page = self.client.get(reverse("admin:messaging_message_change", args=[message.pk]))
        self.assertContains(page, file_url)
        response = self.client.get(file_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), image.file.open("rb").read())
        # Non-staff are sent to the admin login.
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(file_url).status_code, 302)


class CacheSettingTests(TestCase):
    def test_cache_is_shared_through_the_database(self):
        self.assertEqual(settings.CACHES["default"]["BACKEND"],
                         "django.core.cache.backends.db.DatabaseCache")
        cache.set("moveon-check", 3)
        self.assertEqual(cache.get("moveon-check"), 3)
