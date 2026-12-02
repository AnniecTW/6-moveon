from django.contrib import admin, messages
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.contrib.auth.admin import UserAdmin
from django.db.models import Q

from .models import (
    AISearchLog,
    ContentReport,
    ItemCategory,
    ItemType,
    Listing,
    ListingImage,
    PriceRecommendation,
    Transaction,
    User,
    WatchlistItem,
)


@admin.register(User)
class MoveOnUserAdmin(UserAdmin):
    readonly_fields = UserAdmin.readonly_fields + ("email_verified", "email_verified_at")
    fieldsets = UserAdmin.fieldsets + (
        (
            "MoveOn profile",
            {"fields": ("email_verified", "email_verified_at", "display_name", "account_status")},
        ),
    )
    # UserAdmin's own add_fieldsets is a *separate* minimal form used only on the
    # "+ Add user" creation page (username/password only). Without extending it too,
    # our required custom fields (email, display_name) would be skippable on creation
    # even though they're required everywhere else.
    add_fieldsets = UserAdmin.add_fieldsets + (
        (
            "MoveOn profile",
            {"fields": ("email", "display_name", "email_verified", "email_verified_at", "account_status")},
        ),
    )
    list_display = ("username", "display_name", "email", "account_status", "is_staff")
    list_filter = ("account_status", "is_staff", "is_superuser", "is_active")


@admin.register(ItemCategory)
class ItemCategoryAdmin(admin.ModelAdmin):
    list_display = ("category_name",)
    search_fields = ("category_name",)


@admin.register(ItemType)
class ItemTypeAdmin(admin.ModelAdmin):
    list_display = ("item_type_name", "category")
    list_filter = ("category",)
    search_fields = ("item_type_name",)


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    readonly_fields = ("views",)
    class ListingImageInline(admin.TabularInline):
        model = ListingImage
        extra = 0
        readonly_fields = ("url",)
        fields = ("image", "external_url", "position", "uploaded_by", "url")

    list_display = (
        "title",
        "views",
        "seller",
        "item_type",
        "listing_price",
        "status",
        "bundle_eligible",
        "created_at",
    )
    list_filter = ("status", "condition", "bundle_eligible", "fulfillment_option")
    search_fields = ("title", "description")
    inlines = (ListingImageInline,)


@admin.register(PriceRecommendation)
class PriceRecommendationAdmin(admin.ModelAdmin):
    list_display = (
        "listing",
        "previous_price",
        "recommended_price",
        "status",
        "generated_at",
    )
    list_filter = ("status",)


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "listing",
        "buyer",
        "seller",
        "agreed_price",
        "status",
        "created_at",
    )
    list_filter = ("status",)


@admin.register(WatchlistItem)
class WatchlistItemAdmin(admin.ModelAdmin):
    list_display = ("user", "listing", "created_at")
    search_fields = ("user__username", "listing__title")


@admin.register(AISearchLog)
class AISearchLogAdmin(admin.ModelAdmin):
    """Read-only: logs are evidence for the analytics dashboard, not editable data."""

    list_display = ("created_at", "mode", "query", "state", "result_count", "total_ms",
                    "llm_model", "llm_error", "embedding_error", "is_simulated")
    list_filter = ("mode", "state", "is_simulated", "llm_error", "embedding_error")
    search_fields = ("query",)
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ContentReport)
class ContentReportAdmin(admin.ModelAdmin):
    list_display = ("created_at", "target_type", "reason", "status", "reporter", "short_snapshot")
    list_filter = ("status", "reason")
    search_fields = ("snapshot", "details", "reporter__username", "reporter__email")
    readonly_fields = ("reporter", "listing_link", "message_link", "reported_user_link", "reason",
                       "details", "snapshot", "created_at", "reviewed_at")
    fields = readonly_fields[:7] + ("status", "staff_note", "created_at", "reviewed_at")
    actions = ("mark_resolved", "mark_dismissed", "take_down_listings", "suspend_users")

    @admin.display(description="Reported content")
    def short_snapshot(self, report):
        return report.snapshot[:80]

    def save_model(self, request, report, form, change):
        if "status" in form.changed_data and report.status != ContentReport.Status.OPEN:
            report.reviewed_at = timezone.now()
        super().save_model(request, report, form, change)

    @admin.action(description="Mark selected reports as resolved")
    def mark_resolved(self, request, queryset):
        queryset.update(status=ContentReport.Status.RESOLVED, reviewed_at=timezone.now())

    @admin.action(description="Mark selected reports as dismissed")
    def mark_dismissed(self, request, queryset):
        queryset.update(status=ContentReport.Status.DISMISSED, reviewed_at=timezone.now())

    @admin.display(description="Listing")
    def listing_link(self, report):
        if not report.listing_id:
            return "-"
        url = reverse("admin:marketplace_listing_change", args=[report.listing_id])
        return format_html('<a href="{}">{}</a>', url, report.listing)

    @admin.display(description="Message")
    def message_link(self, report):
        if not report.message_id:
            return "-"
        url = reverse("admin:messaging_message_change", args=[report.message_id])
        count = report.message.images.count()
        images = f" ({count} image{'s' if count != 1 else ''})" if count else ""
        return format_html('<a href="{}">View message{}</a>', url, images)

    @admin.display(description="Reported user")
    def reported_user_link(self, report):
        user = report.reported_user
        if user is None:
            return "-"
        url = reverse("admin:marketplace_user_change", args=[user.pk])
        return format_html('<a href="{}">{}</a> ({})', url, user.username,
                           user.get_account_status_display())

    @admin.action(description="Take down the reported listings")
    def take_down_listings(self, request, queryset):
        reports = queryset.filter(listing__isnull=False).select_related("listing")
        listing_ids = {report.listing_id for report in reports}
        Listing.objects.filter(pk__in=listing_ids).update(status=Listing.Status.INACTIVE)
        reports.update(status=ContentReport.Status.RESOLVED, reviewed_at=timezone.now())
        self.message_user(request, f"Took down {len(listing_ids)} listing(s).", messages.SUCCESS)

    @admin.action(description="Suspend the reported users")
    def suspend_users(self, request, queryset):
        reports = list(queryset.select_related("listing", "message"))
        user_ids = {user.pk for user in (report.reported_user for report in reports) if user}
        # Never lock staff out from here.
        user_ids -= set(User.objects.filter(pk__in=user_ids, is_staff=True).values_list("pk", flat=True))
        User.objects.filter(pk__in=user_ids).update(account_status=User.AccountStatus.SUSPENDED)
        # A suspended seller's live listings come down with them.
        Listing.objects.filter(seller_id__in=user_ids, status=Listing.Status.ACTIVE).update(
            status=Listing.Status.INACTIVE)
        queryset.filter(Q(listing__seller_id__in=user_ids) | Q(message__sender_id__in=user_ids)).update(
            status=ContentReport.Status.RESOLVED, reviewed_at=timezone.now())
        self.message_user(request, f"Suspended {len(user_ids)} user(s).", messages.SUCCESS)

    def has_add_permission(self, request):
        return False
