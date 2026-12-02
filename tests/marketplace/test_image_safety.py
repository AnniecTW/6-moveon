import io
import shutil
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from marketplace.image_safety import (
    ImageRejected, SafetyCheckUnavailable, check_safe_search, clean_image,
)
from marketplace.models import Listing, ListingImage, ItemCategory, ItemType
from messaging.models import Conversation, MessageImage

MB = 1024 * 1024


def photo(image_format="JPEG", size=(40, 20), exif=None, frames=1, name=None):
    output = io.BytesIO()
    images = [Image.new("RGB", size, color) for color in ("#718e70", "#e0b060", "#7aa6c2")[:frames]]
    options = {"exif": exif} if exif is not None else {}
    if frames > 1:
        options.update(save_all=True, append_images=images[1:], duration=100, loop=0)
    images[0].save(output, format=image_format, **options)
    extension = {"JPEG": "jpg"}.get(image_format, image_format.lower())
    return SimpleUploadedFile(name or f"photo.{extension}", output.getvalue())


def exif_with_location():
    exif = Image.Exif()
    exif[0x0112] = 6                      # Orientation: rotate 90 degrees
    exif[0x010F] = "Test camera maker"    # Make
    exif[0x8825] = {1: "N", 2: (40.0, 6.0, 0.0), 3: "W", 4: (88.0, 14.0, 0.0)}  # GPS
    return exif


def vision_reply(**likelihoods):
    reply = Mock()
    reply.raise_for_status.return_value = None
    reply.json.return_value = {"responses": [{"safeSearchAnnotation": {
        "adult": "VERY_UNLIKELY", "spoof": "VERY_UNLIKELY", "medical": "VERY_UNLIKELY",
        "violence": "VERY_UNLIKELY", "racy": "VERY_UNLIKELY", **likelihoods,
    }}]}
    return reply


class CleanImageTests(TestCase):
    def test_metadata_is_removed_and_rotation_applied(self):
        cleaned = clean_image(photo(exif=exif_with_location()), max_bytes=5 * MB)
        with Image.open(cleaned.file) as image:
            self.assertEqual(image.size, (20, 40))
            self.assertEqual(len(image.getexif()), 0)
            self.assertNotIn("exif", image.info)
        self.assertEqual(cleaned.content_type, "image/jpeg")

    def test_png_text_chunks_are_removed(self):
        from PIL.PngImagePlugin import PngInfo
        info = PngInfo()
        info.add_text("Comment", "home address")
        output = io.BytesIO()
        Image.new("RGB", (8, 8)).save(output, "PNG", pnginfo=info)
        cleaned = clean_image(SimpleUploadedFile("a.png", output.getvalue()), max_bytes=5 * MB)
        with Image.open(cleaned.file) as image:
            self.assertNotIn("Comment", image.info)

    def test_animated_and_gif_images_are_rejected(self):
        for upload in (photo("GIF"), photo("GIF", frames=3), photo("WEBP", frames=3),
                       photo("PNG", frames=3)):
            with self.subTest(upload=upload.name), self.assertRaises(ImageRejected):
                clean_image(upload, max_bytes=5 * MB)

    def test_48_megapixel_phone_photo_is_accepted_and_scaled_down(self):
        cleaned = clean_image(photo(size=(8064, 6048)), max_bytes=5 * MB)
        with Image.open(cleaned.file) as image:
            self.assertEqual(max(image.size), 4096)

    def test_oversized_dimensions_are_rejected(self):
        with self.assertRaises(ImageRejected):
            clean_image(photo(size=(10000, 6000)), max_bytes=5 * MB)

    def test_still_webp_is_accepted(self):
        self.assertEqual(clean_image(photo("WEBP"), max_bytes=5 * MB).extension, "webp")


@override_settings(GOOGLE_VISION_API_KEY="test-vision-key")
class SafeSearchTests(TestCase):
    @patch("marketplace.image_safety.requests.post")
    def test_blocks_adult_and_violent_content(self, post):
        for likelihoods in ({"adult": "LIKELY"}, {"violence": "VERY_LIKELY"}, {"racy": "VERY_LIKELY"}):
            post.return_value = vision_reply(**likelihoods)
            with self.subTest(likelihoods=likelihoods), self.assertRaises(ImageRejected):
                check_safe_search(clean_image(photo(), max_bytes=5 * MB).file.read())

    @patch("marketplace.image_safety.requests.post")
    def test_allows_possible_racy_and_medical_content(self, post):
        post.return_value = vision_reply(racy="LIKELY", medical="VERY_LIKELY", spoof="LIKELY")
        check_safe_search(clean_image(photo(), max_bytes=5 * MB).file.read())
        body = post.call_args.kwargs["json"]["requests"][0]
        self.assertEqual(body["features"], [{"type": "SAFE_SEARCH_DETECTION"}])

    @patch("marketplace.image_safety.requests.post", side_effect=requests.Timeout)
    def test_failure_rejects_without_logging_the_key(self, post):
        with self.assertLogs("marketplace.image_safety", "ERROR") as logs, \
                self.assertRaises(SafetyCheckUnavailable):
            check_safe_search(clean_image(photo(), max_bytes=5 * MB).file.read())
        self.assertNotIn("test-vision-key", "\n".join(logs.output))

    @override_settings(GOOGLE_VISION_API_KEY="")
    @patch("marketplace.image_safety.requests.post")
    def test_skipped_without_a_key(self, post):
        check_safe_search(b"anything")
        post.assert_not_called()


class UploadSafetyTests(TestCase):
    def setUp(self):
        media_root = Path(mkdtemp(prefix="moveon-image-safety-"))
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media_root)
        override.enable()
        self.addCleanup(override.disable)
        users = get_user_model().objects
        self.seller = users.create_user(username="seller", email="seller@illinois.edu",
                                        email_verified=True, email_verified_at=timezone.now())
        self.buyer = users.create_user(username="buyer", email="buyer@illinois.edu",
                                       email_verified=True, email_verified_at=timezone.now())
        kind = ItemType.objects.create(category=ItemCategory.objects.create(category_name="Furniture"),
                                       item_type_name="Desk")
        listing = Listing.objects.create(seller=self.seller, item_type=kind, title="Desk",
                                         listing_price="10.00", condition=Listing.Condition.GOOD,
                                         status=Listing.Status.ACTIVE,
                                         fulfillment_option=Listing.Fulfillment.PICKUP)
        self.conversation = Conversation.objects.create(listing=listing, buyer=self.buyer,
                                                        seller=self.seller)

    def upload_listing_photo(self, upload):
        self.client.force_login(self.seller)
        return self.client.post(reverse("listing_image_upload"), {"file": upload})

    def upload_message_image(self, upload):
        self.client.force_login(self.buyer)
        return self.client.post(reverse("messaging_upload"),
                                {"conversationId": self.conversation.pk, "file": upload})

    def test_saved_files_have_no_metadata(self):
        self.assertEqual(self.upload_listing_photo(photo(exif=exif_with_location())).status_code, 201)
        self.assertEqual(self.upload_message_image(photo(exif=exif_with_location())).status_code, 201)
        for field in (ListingImage.objects.get().image, MessageImage.objects.get().file):
            with field.open("rb") as stored, Image.open(stored) as image:
                self.assertEqual(len(image.getexif()), 0)

    def test_gif_is_rejected_for_both_uploads(self):
        self.assertEqual(self.upload_listing_photo(photo("GIF")).status_code, 400)
        self.assertEqual(self.upload_message_image(photo("GIF")).status_code, 400)
        self.assertFalse(ListingImage.objects.exists() or MessageImage.objects.exists())

    @override_settings(GOOGLE_VISION_API_KEY="test-vision-key")
    @patch("marketplace.image_safety.requests.post")
    def test_flagged_images_are_not_saved(self, post):
        post.return_value = vision_reply(adult="VERY_LIKELY")
        self.assertEqual(self.upload_listing_photo(photo()).status_code, 400)
        self.assertEqual(self.upload_message_image(photo()).status_code, 400)
        self.assertFalse(ListingImage.objects.exists() or MessageImage.objects.exists())

    @override_settings(GOOGLE_VISION_API_KEY="test-vision-key")
    @patch("marketplace.image_safety.requests.post", side_effect=requests.ConnectionError)
    def test_images_are_not_saved_when_the_check_fails(self, post):
        self.assertEqual(self.upload_listing_photo(photo()).status_code, 503)
        self.assertEqual(self.upload_message_image(photo()).status_code, 503)
        self.assertFalse(ListingImage.objects.exists() or MessageImage.objects.exists())
