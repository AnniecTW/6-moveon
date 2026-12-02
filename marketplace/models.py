import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.signals import post_delete
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone

from .validation import ValidatedSaveModel, database_for, participant_errors


class User(AbstractUser):
    """
    Represents one unified student account on MoveOn.

    There are no separate Buyer/Seller accounts — a single account can
    create listings, buy listings, build bundles, and message other
    users. Buyer/seller are contextual roles, not separate models.

    Extends Django's AbstractUser to keep all standard authentication
    behavior (password hashing, permissions, is_active/is_staff/etc.)
    while adding the university-specific fields the marketplace needs.
    """

    class AccountStatus(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"

    email = models.EmailField(unique=True)
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    google_subject = models.CharField(max_length=255, unique=True, null=True, blank=True)
    display_name = models.CharField(max_length=150)
    account_status = models.CharField(
        max_length=20,
        choices=AccountStatus.choices,
        default=AccountStatus.ACTIVE,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_name"]

    def __str__(self):
        return self.display_name or self.username

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if self.pk and (update_fields is None or "email" in update_fields):
            previous = type(self).objects.filter(pk=self.pk).values_list("email", flat=True).first()
            if previous is not None and previous.lower() != self.email.lower():
                self.email_verified = False
                self.email_verified_at = None
                if update_fields is not None:
                    kwargs["update_fields"] = set(update_fields) | {"email_verified", "email_verified_at"}
                EmailVerification.objects.filter(user_id=self.pk).delete()
        result = super().save(*args, **kwargs)
        if update_fields is None or {"email", "email_verified", "email_verified_at"} & set(update_fields):
            from .email_state import sync_campus_email

            # Allauth initializes new social users' emails after saving the User.
            # Only update metadata that already exists at this point.
            sync_campus_email(self, existing_only=True)
        return result


class EmailVerification(models.Model):
    """One outstanding campus email challenge per account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_challenge"
    )
    request_id = models.UUIDField()
    code_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    sent_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)


class ItemCategory(models.Model):
    """
    Represents a broad marketplace category, such as Furniture or
    Electronics. Exists to group related ItemTypes (e.g. Sofa, Desk)
    under a shared, browsable taxonomy.
    """

    category_name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ["category_name"]

    def __str__(self):
        return self.category_name


class ItemType(models.Model):
    """
    Represents a specific kind of item within a broader ItemCategory,
    e.g. "Sofa" or "Desk" under "Furniture". Listings and bundle
    requests reference this specific level, not the broad category.
    """

    category = models.ForeignKey(
        ItemCategory, on_delete=models.PROTECT, related_name="item_types"
    )
    item_type_name = models.CharField(max_length=100)

    class Meta:
        ordering = ["category", "item_type_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "item_type_name"],
                name="unique_item_type_per_category",
            )
        ]

    def __str__(self):
        return f"{self.category.category_name} / {self.item_type_name}"


class Listing(ValidatedSaveModel):
    """
    Represents one item a student has posted for sale. Central object
    of the marketplace: sellers create these, buyers browse/purchase
    them, and bundles/price recommendations reference them.
    """

    class Condition(models.TextChoices):
        NEW = "NEW", "New"
        LIKE_NEW = "LIKE_NEW", "Like New"
        GOOD = "GOOD", "Good"
        FAIR = "FAIR", "Fair"
        POOR = "POOR", "Poor"

    class Fulfillment(models.TextChoices):
        PICKUP = "PICKUP", "Pickup"
        DELIVERY = "DELIVERY", "Delivery"
        BOTH = "BOTH", "Pickup / Delivery"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        ACTIVE = "ACTIVE", "Active"
        RESERVED = "RESERVED", "Reserved"
        SOLD = "SOLD", "Sold"
        INACTIVE = "INACTIVE", "Inactive"

    class PricingPlan(models.TextChoices):
        BALANCED = "BALANCED", "Balanced"
        MAXIMIZE_VALUE = "MAXIMIZE_VALUE", "Maximize Value"
        SELL_BEFORE_MOVE = "SELL_BEFORE_MOVE", "Sell Before I Move"

    class BundleDiscountSpeed(models.TextChoices):
        CONSERVATIVE = "CONSERVATIVE", "Conservative"
        MODERATE = "MODERATE", "Moderate"
        AGGRESSIVE = "AGGRESSIVE", "Aggressive"

    listing_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    MAX_IMAGES = 8


    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="listings"
    )
    item_type = models.ForeignKey(
        ItemType, on_delete=models.PROTECT, related_name="listings"
    )
    title = models.CharField(max_length=200)
    brand = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    image_url = models.URLField(blank=True)
    condition = models.CharField(max_length=20, choices=Condition.choices)
    listing_price = models.DecimalField(max_digits=8, decimal_places=2)
    retail_price = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    benchmark_price = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    benchmark_low = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    benchmark_high = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    valuation_metadata = models.JSONField(default=dict, blank=True)
    move_out_date = models.DateField(null=True, blank=True)
    minimum_price = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    urgent_minimum_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    original_listing_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, editable=False)
    urgent_floor_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(100)],
    )
    deadline_base_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    deadline_start_date = models.DateField(null=True, blank=True)
    deadline_end_date = models.DateField(null=True, blank=True)
    deadline_start_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    deadline_floor = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    deadline_urgent_floor = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    deadline_gamma = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    deadline_policy_version = models.CharField(max_length=32, blank=True)
    deadline_below_floor_opt_in = models.BooleanField(default=False)
    deadline_revision = models.PositiveIntegerField(default=0)
    bundle_eligible = models.BooleanField(default=False)
    bundle_discount_speed = models.CharField(
        max_length=12, choices=BundleDiscountSpeed.choices,
        default=BundleDiscountSpeed.MODERATE,
    )
    sell_no_matter_what = models.BooleanField(default=False)
    fulfillment_option = models.CharField(max_length=20, choices=Fulfillment.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    pricing_plan = models.CharField(max_length=20, choices=PricingPlan.choices, blank=True, default="")
    views = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self._state.adding and self.original_listing_price is None:
            self.original_listing_price = self.listing_price
        elif not self._state.adding:
            self.original_listing_price = type(self).objects.using(database_for(self)).filter(
                pk=self.pk
            ).values_list("original_listing_price", flat=True).first()
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self._state.adding and self.pk:
            database = database_for(self)
            previous_owner = (
                type(self)
                .objects.using(database)
                .filter(pk=self.pk)
                .values_list("seller_id", flat=True)
                .first()
            )
            if previous_owner != self.seller_id and (
                self.transactions.using(database).exists()
                or self.conversations.using(database).exists()
                or self.bundle_items.using(database)
                .filter(conversations__isnull=False)
                .exists()
            ):
                raise ValidationError(
                    {
                        "seller": "The owner cannot change after a transaction or conversation references this listing."
                    }
                )

    @property
    def cover_image_url(self):
        prefetched_images = getattr(self, "_prefetched_objects_cache", {}).get("images")
        if prefetched_images is None:
            image = self.images.order_by("position", "id").first()
        else:
            image = prefetched_images[0] if prefetched_images else None
        return image.url if image else self.image_url or ""

    def get_absolute_url(self):
        return reverse("listing-detail-url", kwargs={"primary_key": self.pk})

    def __str__(self):
        return self.title


class ListingImage(ValidatedSaveModel):
    """A user-uploaded or externally hosted image attached to a listing."""

    listing = models.ForeignKey(
        Listing,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="images",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listing_images",
    )
    image = models.ImageField(upload_to="listing_images/%Y/%m/", blank=True)
    external_url = models.URLField(blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]

    def clean(self):
        super().clean()
        has_image = bool(self.image)
        has_external_url = bool((self.external_url or "").strip())
        if has_image == has_external_url:
            raise ValidationError(
                "Provide exactly one of an uploaded image or an external image URL."
            )

    @property
    def url(self):
        return self.image.url if self.image else self.external_url

    def __str__(self):
        return f"Image {self.pk} for {self.listing or 'unattached listing'}"


@receiver(post_delete, sender=ListingImage)
def delete_listing_image_file(sender, instance, **kwargs):
    if instance.image:
        instance.image.storage.delete(instance.image.name)


class WatchlistItem(models.Model):
    """A listing saved to a user's persistent marketplace watchlist."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="watchlist_items",
    )
    listing = models.ForeignKey(
        Listing,
        on_delete=models.CASCADE,
        related_name="watchlist_entries",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "listing"],
                name="unique_listing_per_user_watchlist",
            )
        ]

    def __str__(self):
        return f"{self.user}: {self.listing.title}"


class PriceRecommendation(models.Model):
    """
    Represents one deadline price-change suggestion for a listing,
    typically as its move-out date approaches. Kept separate from the
    listing's static benchmark fields so a history of suggestions can
    exist without overwriting the listing itself.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        MODIFIED = "MODIFIED", "Modified"
        EXPIRED = "EXPIRED", "Expired"

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="price_recommendations"
    )
    previous_price = models.DecimalField(max_digits=8, decimal_places=2)
    recommended_price = models.DecimalField(max_digits=8, decimal_places=2)
    applied_price = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    generated_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    rationale = models.TextField(blank=True)
    policy_version = models.CharField(max_length=32, blank=True)
    schedule_revision = models.PositiveIntegerField(default=0)
    schedule_date = models.DateField(null=True, blank=True)
    below_floor = models.BooleanField(default=False)

    class Meta:
        ordering = ["-generated_at"]
        constraints = [
            models.UniqueConstraint(fields=["listing"], condition=models.Q(status="PENDING"), name="one_pending_deadline_rec")
        ]

    def __str__(self):
        return (
            f"{self.listing.title}: {self.previous_price} -> {self.recommended_price}"
        )


class DeadlineNotification(models.Model):
    """A one-way MoveOn inbox reminder for a deadline price proposal."""

    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="deadline_notifications",
    )
    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="deadline_notifications",
    )
    recommendation = models.ForeignKey(
        PriceRecommendation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="inbox_notifications",
    )
    schedule_revision = models.PositiveIntegerField()
    trigger_days = models.PositiveSmallIntegerField()
    suggested_price_snapshot = models.DecimalField(max_digits=8, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["listing", "schedule_revision", "trigger_days"],
                name="unique_deadline_trigger",
            ),
        ]


class Transaction(ValidatedSaveModel):
    """
    Records one purchase/reservation lifecycle for a listing: who
    bought it, from whom, at what price, and its pickup/completion
    status. Payment processing itself is out of scope — this only
    tracks the marketplace-side agreement and state.
    """

    class Status(models.TextChoices):
        PENDING_PICKUP = "PENDING_PICKUP", "Pending Pickup"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    transaction_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    conversation = models.ForeignKey("messaging.Conversation", on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions")
    listing = models.ForeignKey(
        Listing, on_delete=models.PROTECT, related_name="transactions"
    )
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="purchases"
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales"
    )
    bundle = models.ForeignKey(
        "bundles.Bundle",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
    )
    bundle_item = models.ForeignKey(
        "bundles.BundleItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
    )
    agreed_price = models.DecimalField(max_digits=8, decimal_places=2)
    benchmark_price_snapshot = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING_PICKUP
    )
    meetup_datetime = models.DateTimeField(null=True, blank=True)
    meetup_location = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(buyer=models.F("seller")),
                name="transaction_distinct_participants",
            )
        ]

    def clean(self):
        super().clean()
        owner_id = (
            Listing.objects.using(database_for(self))
            .filter(pk=self.listing_id)
            .values_list("seller_id", flat=True)
            .first()
            if self.listing_id
            else None
        )
        errors = participant_errors(self.buyer_id, self.seller_id, owner_id)
        if self.conversation_id:
            conversation = self.conversation
            if conversation.listing_id != self.listing_id:
                errors["conversation"] = "The conversation must reference this listing."
            elif conversation.buyer_id != self.buyer_id:
                errors["conversation"] = "The conversation must reference this buyer."
            elif conversation.seller_id != self.seller_id:
                errors["conversation"] = "The conversation must reference this seller."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Transaction #{self.pk}: {self.listing.title}"


class AISearchLog(models.Model):
    """One search request that had a query, for the AI search analytics dashboard.

    Stores token counts rather than prices; the dashboard prices tokens from
    settings, so a price change never rewrites stored history.
    """

    class Mode(models.TextChoices):
        AI = "ai", "AI"
        KEYWORD = "keyword", "Keyword"

    # A default instead of auto_now_add lets the simulation command backfill history.
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_search_logs",
    )
    mode = models.CharField(max_length=10, choices=Mode.choices)
    query = models.CharField(max_length=200)
    # Names of the structured filters the shopper set, e.g. ["max_price", "category"].
    filters_used = models.JSONField(default=list, blank=True)
    # browse_context's search_state; blank for keyword searches.
    state = models.CharField(max_length=32, blank=True)
    result_count = models.PositiveIntegerField(default=0)
    candidate_count = models.PositiveIntegerField(null=True, blank=True)
    retrieved_count = models.PositiveIntegerField(null=True, blank=True)
    total_ms = models.PositiveIntegerField()
    embedding_ms = models.PositiveIntegerField(null=True, blank=True)
    llm_ms = models.PositiveIntegerField(null=True, blank=True)
    embedding_model = models.CharField(max_length=80, blank=True)
    # Texts that missed the embedding cache and were sent to the API.
    embedding_texts_sent = models.PositiveIntegerField(null=True, blank=True)
    # Characters sent for embedding; the API reports no token counts, so cost is estimated.
    embedding_chars = models.PositiveIntegerField(null=True, blank=True)
    embedding_error = models.CharField(max_length=32, blank=True)
    llm_model = models.CharField(max_length=80, blank=True)
    prompt_tokens = models.PositiveIntegerField(null=True, blank=True)
    completion_tokens = models.PositiveIntegerField(null=True, blank=True)
    reasoning_tokens = models.PositiveIntegerField(null=True, blank=True)
    llm_error = models.CharField(max_length=32, blank=True)
    is_simulated = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            # The dashboard filters by data source and time window.
            models.Index(fields=["is_simulated", "created_at"], name="aisearchlog_source_time"),
        ]

    def __str__(self):
        return f"{self.get_mode_display()} search {self.query[:40]!r} ({self.state or 'keyword'})"


class ContentReport(models.Model):
    """A user's report about a listing or a message, reviewed by staff in the admin."""

    class Reason(models.TextChoices):
        PROHIBITED = "prohibited", "Prohibited or unsafe item"
        MISLEADING = "misleading", "Misleading or wrong details"
        SCAM = "scam", "Scam or fraud"
        OFFENSIVE = "offensive", "Offensive or explicit content"
        HARASSMENT = "harassment", "Harassment or threats"
        SPAM = "spam", "Spam"
        OTHER = "other", "Something else"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"
        DISMISSED = "dismissed", "Dismissed"

    LISTING_REASONS = (Reason.PROHIBITED, Reason.MISLEADING, Reason.SCAM, Reason.OFFENSIVE,
                       Reason.SPAM, Reason.OTHER)
    MESSAGE_REASONS = (Reason.HARASSMENT, Reason.SCAM, Reason.OFFENSIVE, Reason.SPAM, Reason.OTHER)

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="content_reports",
    )
    # Kept when the listing or message is deleted, so staff still see the snapshot.
    listing = models.ForeignKey(
        Listing, null=True, blank=True, on_delete=models.SET_NULL, related_name="reports",
    )
    message = models.ForeignKey(
        "messaging.Message", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="reports",
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    details = models.TextField(max_length=500, blank=True)
    snapshot = models.TextField(
        blank=True, help_text="The listing title or message text when it was reported.",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    staff_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(listing__isnull=True) | models.Q(message__isnull=True),
                name="content_report_single_target",
            ),
            models.UniqueConstraint(
                fields=["reporter", "listing"], condition=models.Q(listing__isnull=False),
                name="content_report_once_per_listing",
            ),
            models.UniqueConstraint(
                fields=["reporter", "message"], condition=models.Q(message__isnull=False),
                name="content_report_once_per_message",
            ),
        ]

    @property
    def target_type(self):
        if self.listing_id:
            return "Listing"
        if self.message_id:
            return "Message"
        return "Deleted"

    @property
    def reported_user(self):
        """The seller of a reported listing, or the sender of a reported message."""
        if self.listing_id:
            return self.listing.seller
        if self.message_id:
            return self.message.sender
        return None

    def __str__(self):
        return f"{self.target_type} report: {self.get_reason_display()} ({self.get_status_display()})"
