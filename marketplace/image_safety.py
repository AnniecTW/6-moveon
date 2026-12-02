"""Clean uploaded images and check them with Google Cloud Vision SafeSearch.

Every upload is decoded and saved again, so EXIF data (such as GPS location
and camera details), XMP and comments are dropped. Only still JPEG, PNG and
WebP images are accepted.

SafeSearch runs when GOOGLE_VISION_API_KEY is set. Synchronous Vision
requests are processed in memory, and Google does not use the content to
train Vision models: https://cloud.google.com/vision/docs/data-usage
"""

import base64
import io
import logging
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}
# Allows 48-megapixel phone photos; everything is scaled down to MAX_SIDE anyway.
MAX_PIXELS = 50_000_000
MAX_SIDE = 4096          # Larger photos are scaled down when re-encoded.
CHECK_SIDE = 1024        # Vision gets a smaller copy, which is enough to classify.
VISION_URL = "https://vision.googleapis.com/v1/images:annotate"
VISION_TIMEOUT_SECONDS = 10

# Likelihood levels from the Vision API, lowest to highest.
LIKELIHOOD = ["UNKNOWN", "VERY_UNLIKELY", "UNLIKELY", "POSSIBLE", "LIKELY", "VERY_LIKELY"]
# Block at or above these levels. Racy is stricter so clothing listings still pass.
BLOCK_AT = {"adult": "LIKELY", "violence": "LIKELY", "racy": "VERY_LIKELY"}


class ImageRejected(Exception):
    """The upload is not an accepted image, or SafeSearch flagged it."""


class SafetyCheckUnavailable(Exception):
    """Vision could not be reached, so the image was not accepted."""


@dataclass
class CleanImage:
    file: ContentFile
    content_type: str
    extension: str


def clean_image(upload, *, max_bytes):
    """Return a re-encoded copy of a still image with its metadata removed."""
    if upload is None or upload.size == 0 or upload.size > max_bytes:
        raise ImageRejected(f"Choose an image that is {max_bytes // (1024 * 1024)}MB or smaller.")
    try:
        upload.seek(0)
        with Image.open(upload) as probe:
            image_format = probe.format
            if probe.width * probe.height > MAX_PIXELS:
                raise ImageRejected("The image dimensions are too large.")
            probe.verify()
        if image_format not in FORMATS:
            raise ImageRejected("Use a JPEG, PNG or WebP image.")
        upload.seek(0)
        with Image.open(upload) as image:
            if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) > 1:
                raise ImageRejected("Animated images aren't accepted. Use a still photo.")
            image.load()
            # Apply the EXIF rotation before the EXIF data is dropped.
            image = ImageOps.exif_transpose(image)
            image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            if image_format == "JPEG":
                image.convert("RGB").save(output, "JPEG", quality=88, optimize=True)
            elif image_format == "PNG":
                if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    image = image.convert("RGBA")
                image.save(output, "PNG", optimize=True)
            else:
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                image.save(output, "WEBP", quality=88)
    except ImageRejected:
        raise
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError, SyntaxError):
        raise ImageRejected("The file is not a valid image.") from None
    content_type, extension = FORMATS[image_format]
    return CleanImage(ContentFile(output.getvalue()), content_type, extension)


def _check_copy(data):
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((CHECK_SIDE, CHECK_SIDE), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=85)
    return base64.b64encode(output.getvalue()).decode("ascii")


def check_safe_search(data):
    """Raise ImageRejected if SafeSearch flags the image.

    Without an API key the check is skipped, so local development and tests
    work offline. With a key, any failure keeps the image out.
    """
    api_key = getattr(settings, "GOOGLE_VISION_API_KEY", "")
    if not api_key:
        return None
    body = {"requests": [{
        "image": {"content": _check_copy(data)},
        "features": [{"type": "SAFE_SEARCH_DETECTION"}],
    }]}
    try:
        response = requests.post(
            VISION_URL, params={"key": api_key}, json=body, timeout=VISION_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        result = response.json()["responses"][0]
    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        # Log the error type only; the request URL contains the API key.
        logger.error("SafeSearch check failed: %s", type(exc).__name__)
        raise SafetyCheckUnavailable() from None
    if "error" in result:
        logger.error("SafeSearch check failed: Vision error %s", result["error"].get("code"))
        raise SafetyCheckUnavailable()
    annotation = result.get("safeSearchAnnotation", {})
    level = {name: rank for rank, name in enumerate(LIKELIHOOD)}
    flagged = [
        category for category, threshold in BLOCK_AT.items()
        if level.get(annotation.get(category), 0) >= level[threshold]
    ]
    if flagged:
        logger.info("SafeSearch blocked an upload: %s", ", ".join(flagged))
        raise ImageRejected("This image can't be uploaded because it may contain explicit or violent content.")
    return annotation


def prepare_upload(upload, *, max_bytes):
    """Clean an upload, then check it. Raises ImageRejected or SafetyCheckUnavailable."""
    cleaned = clean_image(upload, max_bytes=max_bytes)
    check_safe_search(cleaned.file.read())
    cleaned.file.seek(0)
    return cleaned
