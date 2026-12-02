import csv
import logging
from datetime import date, timedelta
from decimal import Decimal
from django.db.models import Count, F, Q, Sum
from messaging.models import Conversation
from bundles.models import Bundle

from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.contrib.auth import logout
from allauth.account.utils import perform_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordResetConfirmView, PasswordResetView
from django.conf import settings
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.shortcuts import get_object_or_404, redirect, render
from django.template import loader
from django.views import View
from django.views.generic import ListView, UpdateView
from .image_safety import ImageRejected, SafetyCheckUnavailable, prepare_upload
from .auth_forms import CampusAuthenticationForm, ListingSignupForm
from .auth_backend import credential_user, has_campus_access
from .email_verification import EmailDeliveryError, consume_code, issue_code
from .oauth import google_configured
from .models import DeadlineNotification, ItemCategory, ItemType, Listing, ListingImage, PriceRecommendation, Transaction, User, WatchlistItem
from django.views.generic import CreateView, DetailView
from django.contrib.auth.mixins import LoginRequiredMixin
from .featured import decorate_listing, discount_percent
from .browse import browse_context
from .forms import ListingCreateForm, SellerSettingsForm, PurchaseHistorySearchForm
from .charts import listing_inquiry_data
from .validation import database_for
from .pricing.inventory import active_observations, recommend_for_item_type
from .embeddings import active_model_name
from .pricing.semantic import suggest_types, suggestion_source
from .pricing.deadline import decide, evaluate_listing


def _safe_return(request):
    target = request.POST.get("next") or request.GET.get("next") or request.session.get("account_next")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return target
    return reverse("home")


def _account_context(request, **extra):
    context = browse_context(request)
    context.update(extra)
    context["auth_overlay"] = True
    context["google_configured"] = google_configured()
    context["account_next"] = request.session.get("account_next", reverse("home"))
    context["return_to_messages"] = context["account_next"].startswith(reverse("messages"))
    context["console_email_backend"] = settings.EMAIL_BACKEND in (
        "marketplace.mail_backends.ReadableConsoleEmailBackend",
        "django.core.mail.backends.console.EmailBackend",
    )
    return context


def _pending_user(request):
    uid = request.session.get("pending_verification_user_id")
    return User.objects.filter(pk=uid).first() if uid else None


def _account_after_verification(request):
    if request.session.pop("verification_login_method", None) == "google":
        request.session["google_verified_notice"] = True
    target = _safe_return(request)
    if target == reverse("home"):
        return redirect("account")
    return redirect(reverse("account") + "?" + urlencode({"next": target}))


def account_view(request):
    if request.user.is_authenticated:
        if has_campus_access(request.user):
            return redirect("home")
        return render(request, "marketplace/account.html", _account_context(
            request, auth_mode="restricted", restricted_admin=request.user.is_staff,
            restricted_campus_email=request.user.email.lower().endswith("@illinois.edu"),
        ))

    if request.method == "GET":
        target = request.GET.get("next")
        request.session["account_next"] = (
            target if target and url_has_allowed_host_and_scheme(
                target, {request.get_host()}, require_https=request.is_secure()
            ) else reverse("home")
        )
    mode = request.POST.get("mode") if request.method == "POST" else request.GET.get("mode")
    mode = "signup" if mode == "signup" else "login"
    data = request.POST if request.method == "POST" else None
    form = (
        ListingSignupForm(data)
        if mode == "signup"
        else CampusAuthenticationForm(request, data=data)
    )
    if request.method == "POST":
        if form.is_valid():
            if mode == "signup":
                user = form.save()
                request.session["pending_verification_user_id"] = user.pk
                request.session["verification_login_method"] = "password"
                try:
                    issue_code(user)
                except EmailDeliveryError:
                    request.session["verification_delivery_error"] = True
                return redirect("account_verify")
            return perform_login(
                request, form.get_user(), email_verification="none",
                redirect_url=_safe_return(request),
            )
        if mode == "login":
            candidate = credential_user(request.POST.get("username", "").strip(), request.POST.get("password", ""))
            if candidate:
                if candidate.is_active and candidate.account_status == User.AccountStatus.ACTIVE and not has_campus_access(candidate) and candidate.email.lower().endswith("@illinois.edu"):
                    candidate.email_verified = False
                    candidate.email_verified_at = None
                    candidate.save(update_fields=["email_verified", "email_verified_at"])
                    request.session["pending_verification_user_id"] = candidate.pk
                    request.session["verification_login_method"] = "password"
                    try:
                        issue_code(candidate)
                    except EmailDeliveryError:
                        request.session["verification_delivery_error"] = True
                    return redirect("account_verify")
    response = render(request, "marketplace/account.html", _account_context(
        request, auth_form=form, auth_mode=mode,
        reset_done=request.GET.get("reset") == "done",
        google_error=request.session.pop("google_auth_error", None),
        google_verified_notice=request.session.pop("google_verified_notice", False),
    ))
    return response


def account_verify_view(request):
    user = _pending_user(request)
    if not user:
        return redirect("account")
    if has_campus_access(user):
        request.session.pop("pending_verification_user_id", None)
        return _account_after_verification(request)
    error = None
    if request.method == "POST":
        code = request.POST.get("code", "").strip()
        if not (len(code) == 6 and code.isascii() and code.isdigit()):
            error = "Enter the six-digit verification code."
        else:
            error = consume_code(user, code)
            if error is None:
                request.session.pop("pending_verification_user_id", None)
                return _account_after_verification(request)
    delivery_error = request.session.pop("verification_delivery_error", False)
    cooldown = request.session.pop("verification_cooldown", False)
    resent = request.session.pop("verification_resent", False)
    return render(request, "marketplace/account.html", _account_context(
        request, auth_mode="verify", verify_email=user.email, verify_error=error,
        delivery_error=delivery_error, verification_cooldown=cooldown, verification_resent=resent,
    ))


@require_POST
def account_verify_resend_view(request):
    user = _pending_user(request)
    if not user or has_campus_access(user) or not user.is_active or user.account_status != User.AccountStatus.ACTIVE:
        return redirect("account")
    try:
        if not issue_code(user):
            request.session["verification_cooldown"] = True
        else:
            request.session["verification_resent"] = True
    except EmailDeliveryError:
        request.session["verification_delivery_error"] = True
    return redirect("account_verify")


class CampusPasswordResetView(PasswordResetView):
    template_name = "marketplace/account.html"
    email_template_name = "marketplace/password_reset_email.txt"
    subject_template_name = "marketplace/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(_account_context(self.request, auth_mode="forgot", auth_form=context["form"]))
        return context


class CampusPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "marketplace/account.html"
    success_url = reverse_lazy("account")

    def dispatch(self, request, *args, **kwargs):
        token = kwargs.get("token", "")
        if token.endswith("=") and not token.endswith("=="):
            user = self.get_user(kwargs["uidb64"])
            clean_token = token[:-1]
            if user is not None and self.token_generator.check_token(user, clean_token):
                return redirect(reverse(
                    "password_reset_confirm",
                    kwargs={"uidb64": kwargs["uidb64"], "token": clean_token},
                ))
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        return reverse("account") + "?reset=done"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(_account_context(self.request, auth_mode="reset", auth_form=context.get("form")))
        return context


def privacy_view(request):
    return render(request, "marketplace/privacy.html")


def password_reset_done_view(request):
    return render(request, "marketplace/account.html", _account_context(request, auth_mode="reset_sent"))




@require_POST
def account_logout_view(request):
    logout(request)
    return redirect("home")


# 1. FBV (Manual HttpResponse)
def listing_manual_view(request):
    template = loader.get_template("marketplace/listing_list.html")
    return HttpResponse(
        template.render(browse_context(request, use_local_llm=False), request)
    )


# 2. FBV (render shortcut)
def listing_render_view(request, ai_search=True):
    # The home page offers AI search; the /listings/render/ demo route is keyword-only.
    return render(
        request,
        "marketplace/listing_list.html",
        browse_context(request, use_local_llm=ai_search),
    )


# 3. Base CBV
class ListingBaseView(View):
    def get(self, request):
        return render(
            request,
            "marketplace/listing_list.html",
            browse_context(request, use_local_llm=False),
        )


# 4. Generic CBV
class ListingListView(ListView):  # Naming Pattern: <Model><Purpose>View
    model = Listing
    template_name = "marketplace/listing_list.html"
    context_object_name = "listings"
    ai_search = True  # The /listings/cbv-generic/ demo route turns this off.

    def get_queryset(self):
        self.browse = browse_context(self.request, use_local_llm=self.ai_search)
        return self.browse["listings"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.browse)
        return context


class ListingDetailView(DetailView):
    model = Listing
    template_name = "marketplace/listing_detail.html"
    context_object_name = "listing"
    pk_url_kwarg = "primary_key"

    def get_queryset(self):
        return (
            Listing.objects.filter(status=Listing.Status.ACTIVE)
            .select_related("seller", "item_type__category")
            .prefetch_related("images")
        )

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        if request.method == "GET" and self.object.status == Listing.Status.ACTIVE:
            Listing.objects.filter(pk=self.object.pk).update(views=F("views") + 1)
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["listing"] = decorate_listing(context["listing"])
        context["similar_listings"] = [
            decorate_listing(item)
            for item in (
                self.get_queryset()
                .filter(item_type__category_id=self.object.item_type.category_id)
                .exclude(pk=self.object.pk)[:4]
            )
        ]
        return context


class ListingPreviewView(LoginRequiredMixin, ListingDetailView):
    def get_queryset(self):
        return (
            Listing.objects.filter(
                seller=self.request.user,
                status=Listing.Status.DRAFT,
            )
            .select_related("seller", "item_type__category")
            .prefetch_related("images")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["preview_mode"] = True
        context["similar_listings"] = [
            decorate_listing(item)
            for item in (
                Listing.objects.filter(
                    status=Listing.Status.ACTIVE,
                    item_type__category_id=self.object.item_type.category_id,
                )
                .exclude(pk=self.object.pk)
                .select_related("seller", "item_type__category")
                .prefetch_related("images")[:4]
            )
        ]
        return context


class ListingFormContextMixin:
    form_class = ListingCreateForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["initial_photos"] = context["form"].selected_images_for_display()
        context["cancel_url"] = self.cancel_url()
        return context

    def cancel_url(self):
        """Where Cancel goes: the page the seller came from, or home."""
        request = self.request
        for target in (request.POST.get("next"), request.GET.get("next"),
                       request.META.get("HTTP_REFERER")):
            if (target and url_has_allowed_host_and_scheme(
                    target, {request.get_host()}, require_https=request.is_secure())
                    and urlsplit(target).path != request.path):
                return target
        return reverse("home")

    def get_success_url(self):
        if self.request.POST.get("action") == "preview":
            return reverse(
                "listing-preview-url",
                kwargs={"primary_key": self.object.pk},
            )
        return reverse("home")


@login_required
def initial_price_recommendation(request):
    """Preview a research or current-inventory reference without the current ask."""
    item_type = get_object_or_404(
        ItemType.objects.select_related("category"), pk=request.GET.get("item_type")
    ) if (request.GET.get("item_type") or "").isdigit() else None
    if item_type is None:
        return JsonResponse({"error": "Choose an item type."}, status=400)
    records, profile = suggestion_source()
    listing_id = request.GET.get("listing_id", "")
    edited = Listing.objects.filter(pk=listing_id, seller=request.user).first() if listing_id.isdigit() else None
    result = recommend_for_item_type(
        records, item_type,
        condition=request.GET.get("condition", ""), brand=request.GET.get("brand", ""),
        exclude_listing_id=edited.pk if edited else None,
    )
    return JsonResponse({
        **{key: str(value) if isinstance(value, Decimal) else value
           for key, value in result.items()},
        "data_version": profile["sha256"],
    })


@login_required
def listing_type_suggestions(request):
    """Return source-backed semantic candidates for seller confirmation."""
    title = request.GET.get("title", "")[:80].strip()
    if len(title) < 3:
        return JsonResponse({"candidates": [], "message": "Enter a longer title to find similar item types."})
    category_id = request.GET.get("category", "")
    category = ItemCategory.objects.filter(pk=category_id).first() if category_id.isdigit() else None
    type_id = request.GET.get("item_type", "")
    item_type = ItemType.objects.filter(pk=type_id).first() if type_id.isdigit() else None
    records, profile = suggestion_source()
    listing_id = request.GET.get("listing_id", "")
    edited = Listing.objects.filter(pk=listing_id, seller=request.user).first() if listing_id.isdigit() else None
    try:
        candidates = suggest_types(
            [*records, *active_observations(exclude_listing_id=edited.pk if edited else None)],
            ItemType.objects.select_related("category"), title=title,
            category=category.category_name if category else "",
            item_type=item_type.item_type_name if item_type else "",
        )
    except Exception as exc:
        if not isinstance(exc, (ImportError, OSError, RuntimeError, ValueError)):
            logging.getLogger(__name__).exception("Similar-item search failed")
        return JsonResponse({"candidates": [], "message":
                             "Similar-item search is unavailable. Choose an item type yourself."}, status=503)
    # Price each returned type while the parsed source is already in memory.
    # This makes a seller's selection immediate; saving still recalculates it.
    condition = request.GET.get("condition", "")
    brand = request.GET.get("brand", "")
    for candidate in candidates:
        candidate_type = ItemType.objects.select_related("category").get(pk=candidate["item_type_id"])
        result = recommend_for_item_type(
            records, candidate_type, condition=condition, brand=brand,
            exclude_listing_id=edited.pk if edited else None,
        )
        candidate["price_guide"] = {
            key: str(value) if isinstance(value, Decimal) else value
            for key, value in result.items()
        }
    return JsonResponse({"candidates": candidates, "model": active_model_name(),
                         "data_version": profile["sha256"],
                         "price_guide_condition": condition,
                         "price_guide_brand": brand})


class ListingCreateView(LoginRequiredMixin, ListingFormContextMixin, CreateView):
    model = Listing
    form_class = ListingCreateForm
    template_name = "marketplace/listing_form.html"
    success_url = reverse_lazy("home")

    def form_valid(self, form):
        form.instance.seller = self.request.user
        form.instance.status = Listing.Status.DRAFT
        return super().form_valid(form)


class ListingUpdateView(LoginRequiredMixin, ListingFormContextMixin, UpdateView):
    model = Listing
    form_class = ListingCreateForm
    template_name = "marketplace/listing_form.html"
    success_url = reverse_lazy("home")
    pk_url_kwarg = "primary_key"

    def get_queryset(self):
        return Listing.objects.filter(seller=self.request.user).prefetch_related("images")

    def form_valid(self, form):
        if self.request.POST.get("action") == "preview":
            form.instance.status = Listing.Status.DRAFT
        try:
            return super().form_valid(form)
        except DjangoValidationError as exc:
            form.add_error(None, exc)
            return self.form_invalid(form)


@require_POST
@login_required
def listing_publish(request, primary_key):
    listing = get_object_or_404(
        Listing.objects.filter(
            seller=request.user,
            status=Listing.Status.DRAFT,
        ).prefetch_related("images"),
        pk=primary_key,
    )
    database = database_for(listing)
    image_ids = ListingImage.objects.using(database).filter(
        listing_id=listing.pk
    ).order_by("position", "id").values_list("pk", flat=True)
    fulfillment = listing.fulfillment_option
    form_data = {
        "title": listing.title,
        "listing_price": str(listing.listing_price),
        "condition": listing.condition,
        "item_type": str(listing.item_type_id),
        "category": str(listing.item_type.category_id),
        "match_choice": listing.valuation_metadata.get("semantic_match_choice", "UNREVIEWED"),
        "fulfillment_option": fulfillment,
        "fulfillment_pickup": (
            "on"
            if fulfillment in (Listing.Fulfillment.PICKUP, Listing.Fulfillment.BOTH)
            else ""
        ),
        "fulfillment_delivery": (
            "on"
            if fulfillment in (Listing.Fulfillment.DELIVERY, Listing.Fulfillment.BOTH)
            else ""
        ),
        "description": listing.description,
        "minimum_price": (
            str(listing.minimum_price) if listing.minimum_price is not None else ""
        ),
        "deadline_base_price": (
            str(listing.deadline_base_price) if listing.deadline_base_price is not None else ""
        ),
        "urgent_minimum_price": (
            str(listing.urgent_minimum_price) if listing.urgent_minimum_price is not None else ""
        ),
        "urgent_floor_percentage": (
            str(listing.urgent_floor_percentage) if listing.urgent_floor_percentage is not None else ""
        ),
        "move_out_date": (
            listing.move_out_date.isoformat() if listing.move_out_date else ""
        ),
        "bundle_eligible": "on" if listing.bundle_eligible else "",
        "bundle_discount_speed": listing.bundle_discount_speed,
        "sell_no_matter_what": "on" if listing.sell_no_matter_what else "",
        "image_ids": ",".join(str(image_id) for image_id in image_ids),
    }
    form = ListingCreateForm(data=form_data, instance=listing, user=request.user)
    if not form.is_valid():
        return render(
            request,
            "marketplace/listing_form.html",
            {
                "form": form,
                "initial_photos": form.selected_images_for_display(),
            },
        )

    form.instance.status = Listing.Status.ACTIVE
    try:
        listing = form.save()
    except DjangoValidationError as exc:
        form.add_error(None, exc)
        return render(request, "marketplace/listing_form.html", {
            "form": form, "initial_photos": form.selected_images_for_display(),
        })
    return redirect(listing.get_absolute_url())


MAX_LISTING_IMAGE_BYTES = 5 * 1024 * 1024
MAX_UNATTACHED_LISTING_IMAGES = 30
MAX_ANALYSIS_IMAGES = 3
MAX_IMAGE_ANALYSES_PER_WINDOW = 5
IMAGE_ANALYSIS_RATE_LIMIT_SECONDS = 600


@login_required
@require_POST
def listing_image_upload(request):
    uploaded_file = request.FILES.get("file")
    if uploaded_file is None:
        return JsonResponse({"error": "Choose an image file to upload."}, status=400)

    pending_image = ListingImage(listing=None, uploaded_by=request.user)
    database = database_for(pending_image)
    if (
        ListingImage.objects.using(database)
        .filter(uploaded_by=request.user, listing__isnull=True)
        .count()
        >= MAX_UNATTACHED_LISTING_IMAGES
    ):
        return JsonResponse(
            {"error": "You have too many pending images. Finish a listing before uploading more."},
            status=400,
        )

    try:
        cleaned = prepare_upload(uploaded_file, max_bytes=MAX_LISTING_IMAGE_BYTES)
    except ImageRejected as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except SafetyCheckUnavailable:
        return JsonResponse(
            {"error": "We couldn't check this photo right now. Please try again in a moment."},
            status=503,
        )
    pending_image.image.save(f"{uuid4().hex}.{cleaned.extension}", cleaned.file, save=False)

    pending_image.save(using=database)
    return JsonResponse({"id": pending_image.pk, "url": pending_image.url}, status=201)


@login_required
@require_POST
def listing_image_delete(request):
    try:
        image_id = int(request.POST.get("image_id", ""))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Choose a valid photo."}, status=400)

    pending_image = ListingImage(listing=None, uploaded_by=request.user)
    database = database_for(pending_image)
    image = get_object_or_404(
        ListingImage.objects.using(database),
        pk=image_id,
        uploaded_by=request.user,
    )
    if image.listing_id is not None:
        return JsonResponse({"deleted": False, "deferred": True})

    image.delete(using=database)
    return JsonResponse({"deleted": True})


@login_required
@require_POST
def listing_image_analyze(request):
    raw_ids = request.POST.getlist("image_ids")
    if len(raw_ids) == 1 and "," in raw_ids[0]:
        raw_ids = raw_ids[0].split(",")
    try:
        image_ids = [int(value) for value in raw_ids]
    except (TypeError, ValueError):
        return JsonResponse({"error": "Choose valid photos and try again.", "kind": "photo"}, status=400)
    if not image_ids or len(image_ids) > MAX_ANALYSIS_IMAGES or len(set(image_ids)) != len(image_ids):
        return JsonResponse({"error": "Choose 1 to 3 photos to analyze.", "kind": "photo"}, status=400)

    pending_image = ListingImage(listing=None, uploaded_by=request.user)
    database = database_for(pending_image)
    images = list(
        ListingImage.objects.using(database)
        .filter(pk__in=image_ids, uploaded_by=request.user)
        .filter(Q(listing__isnull=True) | Q(listing__seller=request.user))
    )
    by_id = {image.pk: image for image in images}
    if len(by_id) != len(image_ids):
        return JsonResponse({"error": "One or more photos are unavailable. Please upload them again and retry.", "kind": "photo"}, status=400)
    selected_images = [by_id[image_id] for image_id in image_ids]
    uploaded_images = [image for image in selected_images if image.image]
    if len(uploaded_images) != len(selected_images):
        return JsonResponse({"error": "Photos added by URL cannot be analyzed yet. Upload the image file or enter the details manually.", "kind": "photo"}, status=422)

    rate_limit_key = f"listing-image-analysis:{request.user.pk}"
    if not cache.add(rate_limit_key, 1, timeout=IMAGE_ANALYSIS_RATE_LIMIT_SECONDS):
        try:
            analysis_count = cache.incr(rate_limit_key)
        except ValueError:
            analysis_count = 1
            cache.set(rate_limit_key, analysis_count, timeout=IMAGE_ANALYSIS_RATE_LIMIT_SECONDS)
        if analysis_count > MAX_IMAGE_ANALYSES_PER_WINDOW:
            return JsonResponse(
                {
                    "error": "You've reached the photo analysis limit. Please wait a few minutes and try again.",
                    "kind": "rate_limit",
                },
                status=429,
                headers={"Retry-After": str(IMAGE_ANALYSIS_RATE_LIMIT_SECONDS)},
            )

    item_types = list(
        ItemType.objects.using(database).select_related("category").order_by("category__category_name", "item_type_name")
    )
    if not item_types:
        return JsonResponse({"error": "No listing categories are available right now. Please choose a category manually or try again later.", "kind": "service"}, status=503)

    from .image_analysis import analyze_listing_images

    result, error = analyze_listing_images(uploaded_images, item_types, settings.GEMINI_API_KEY)
    if error:
        status = 422 if error["kind"] == "photo" else 503
        return JsonResponse(error, status=status)
    return JsonResponse(result)


def _seller_profile(user):
    """Keep shared account details in one context shape for future dashboards."""
    return {
        "name": user.display_name or user.get_username(),
        "initial": (user.display_name or user.get_username() or "?")[0].upper(),
        "verified": user.email_verified,
    }


def _unanswered_listing_inquiries(user, participant_field, sender_field):
    """Count listing conversations with no messages or unread messages from the other person."""
    conversations = Conversation.objects.filter(
        **{participant_field: user, "listing__isnull": False}
    )
    needs_response = Q(messages__isnull=True) | Q(
        **{f"messages__sender_id": F(sender_field), "messages__is_read": False}
    )
    return (
        conversations.annotate(
            unanswered=Count("pk", filter=needs_response, distinct=True)
        )
        .filter(unanswered__gt=0)
        .count()
    )


def _seller_dashboard_context(user):
    """Shared, model-backed context for every Seller dashboard route."""
    seller_listings = Listing.objects.filter(seller=user)
    active_listings = seller_listings.filter(status=Listing.Status.ACTIVE)
    reserved_count = seller_listings.filter(status=Listing.Status.RESERVED).count()
    sold_count = seller_listings.filter(status=Listing.Status.SOLD).count()
    upcoming_deadline = date.today() + timedelta(days=7)
    approaching_moveout = seller_listings.filter(
        status__in=[Listing.Status.ACTIVE, Listing.Status.RESERVED],
        move_out_date__range=(date.today(), upcoming_deadline),
    ).count()
    missing_moveout = seller_listings.filter(
        status__in=[Listing.Status.ACTIVE, Listing.Status.RESERVED],
        move_out_date__isnull=True,
    ).count()
    seller_conversations = Conversation.objects.filter(
        seller=user, listing__isnull=False
    )
    unanswered_inquiries = _unanswered_listing_inquiries(
        user, "seller", "buyer_id"
    )
    completed_sales = Transaction.objects.filter(
        seller=user, status=Transaction.Status.COMPLETED
    )
    inquiry_chart = listing_inquiry_data(user)
    return {
        "profile": _seller_profile(user),
        "campus_access": has_campus_access(user),
        "active_count": active_listings.count(),
        "reserved_count": reserved_count,
        "sold_count": sold_count,
        "total_views": seller_listings.aggregate(total=Sum("views"))["total"] or 0,
        "inquiries": seller_conversations.count(),
        "unanswered_inquiries": unanswered_inquiries,
        "approaching_moveout": approaching_moveout,
        "missing_moveout": missing_moveout,
        "listing_inquiry_chart": inquiry_chart,
        "total_earned": completed_sales.aggregate(total=Sum("agreed_price"))["total"] or Decimal("0"),
    }


@login_required
def seller_listings_view(request):
    today = timezone.localdate()
    listings = (
        Listing.objects.filter(seller=request.user)
        .select_related("item_type", "item_type__category")
        .prefetch_related("images", "price_recommendations")
        .annotate(inquiry_count=Count("conversations__buyer", distinct=True))
    )
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "ALL")
    category = request.GET.get("category", "")
    ordering = request.GET.get("ordering", "newest")
    if query:
        listings = listings.filter(title__icontains=query)
    if status and status != "ALL":
        listings = listings.filter(status=status)
    if category:
        listings = listings.filter(item_type__category_id=category)
    listings = listings.order_by("listing_price" if ordering == "price" else "-created_at")

    listing_rows = []
    for listing in listings:
        listing.display_image_url = listing.cover_image_url
        listing.view_count = listing.views
        listing.days_remaining = (
            max((listing.move_out_date - today).days, 0)
            if listing.move_out_date
            else None
        )
        history = [entry for entry in listing.price_recommendations.all()
                   if entry.policy_version.startswith("deadline-")]
        listing.pending_deadline = next((entry for entry in history
                                         if entry.status == PriceRecommendation.Status.PENDING
                                         and entry.schedule_date == today and listing.status == Listing.Status.ACTIVE), None)
        listing.deadline_history = history[:3]
        if listing.pending_deadline and listing.listing_price > 0:
            reduction = listing.listing_price - listing.pending_deadline.recommended_price
            listing.deadline_reduction = reduction
            listing.deadline_reduction_percent = (reduction / listing.listing_price * 100).quantize(Decimal("0.1"))
        listing.valuation_grade = listing.valuation_metadata.get("evidence_grade", "UNKNOWN")
        listing_rows.append(listing)

    return render(
        request,
        "marketplace/seller_listings.html",
        {
            **_buyer_pickups_context(request.user),
            "active_seller_tab": "listings",
            "active_buyer_tab": "",
            "listings": listing_rows,
            "categories": ItemCategory.objects.filter(
                item_types__listings__seller=request.user
            ).distinct(),
            "listing_status_choices": Listing.Status.choices,
            "selected_category": category,
            "selected_status": status,
            "selected_ordering": ordering,
        },
    )


@require_POST
@login_required
def deadline_recommendation_decision(request, recommendation_id):
    recommendation = get_object_or_404(
        PriceRecommendation.objects.filter(listing__seller=request.user), pk=recommendation_id
    )
    try:
        decide(recommendation.pk, request.user.pk, request.POST.get("action"),
               chosen_price=request.POST.get("chosen_price"),
               below_floor_approved=request.POST.get("below_floor_approved") == "on")
        messages.success(request, "Deadline recommendation updated.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("seller-listings")


@require_POST
@login_required
def request_deadline_suggestion(request, primary_key):
    listing = get_object_or_404(Listing, pk=primary_key, seller=request.user)
    recommendation = evaluate_listing(listing.pk)
    listing.refresh_from_db()
    if recommendation:
        messages.success(request, "Your current markdown suggestion is ready below.")
    elif listing.minimum_price is None:
        messages.info(request, "Add your private minimum price and move-out date in Edit to enable markdown suggestions.")
    elif listing.deadline_start_date is None:
        messages.info(request, "Check your move-out date, minimum prices, and markdown base price in Edit to enable suggestions.")
    else:
        messages.info(request, "The deadline curve does not recommend a lower price today. Your listed price has not changed.")
    return redirect(reverse("seller-listings") + f"#listing-{listing.pk}")


@require_POST
@login_required
def open_deadline_notification(request, notification_id):
    notification = get_object_or_404(
        DeadlineNotification, pk=notification_id, seller=request.user,
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
    if notification.resolved_at is None:
        evaluate_listing(notification.listing_id)
    return redirect(reverse("seller-listings") + f"#listing-{notification.listing_id}")


@login_required
def seller_settings_view(request):
    form = SellerSettingsForm()
    return render(
        request,
        "marketplace/seller_settings.html",
        {
            **_buyer_pickups_context(request.user),
            "active_seller_tab": "settings",
            "active_buyer_tab": "",
            "settings_form": form,
            "google_configured": google_configured(),
            "google_connected": request.user.socialaccount_set.filter(provider="google").exists(),
        },
    )


def _pickup_image(listing):
    return listing.cover_image_url


def _transaction_reference_value(transaction):
    return (
        transaction.benchmark_price_snapshot
        or transaction.listing.retail_price
        or transaction.listing.benchmark_price
    )


def _transaction_savings(transaction):
    reference_value = _transaction_reference_value(transaction)
    if reference_value is None:
        return None
    return max(reference_value - transaction.agreed_price, Decimal("0"))


def _buyer_pickups_context(user):
    purchases = list(
        Transaction.objects.filter(buyer=user)
        .exclude(status=Transaction.Status.CANCELLED)
        .select_related(
            "listing",
            "listing__item_type",
            "listing__item_type__category",
            "seller",
            "bundle",
        )
    )
    pending = [
        transaction
        for transaction in purchases
        if transaction.status == Transaction.Status.PENDING_PICKUP
    ]
    buyer_unanswered_inquiries = _unanswered_listing_inquiries(
        user, "buyer", "seller_id"
    )
    pickup_rows = []
    for transaction in pending:
        pickup_rows.append(
            {
                "transaction_id": transaction.pk,
                "listing": transaction.listing,
                "image_url": _pickup_image(transaction.listing),
                "agreed_price": transaction.agreed_price,
                "savings": _transaction_savings(transaction),
                "seller": transaction.seller,
                "meetup_datetime": transaction.meetup_datetime,
                "meetup_location": transaction.meetup_location,
                "status_label": transaction.get_status_display(),
            }
        )

    amount_paid = sum((item.agreed_price for item in purchases), Decimal("0"))
    completed_sales = list(
        Transaction.objects.filter(seller=user, status=Transaction.Status.COMPLETED)
    )
    total_earned = sum((item.agreed_price for item in completed_sales), Decimal("0"))
    known_savings = [value for item in purchases if (value := _transaction_savings(item)) is not None]
    total_saved = sum(known_savings, Decimal("0"))
    estimated_value = sum(
        (value for item in purchases if (value := _transaction_reference_value(item)) is not None),
        Decimal("0"),
    )
    chart_max = max(amount_paid, total_earned, Decimal("1"))
    spent_bar_height = round(float(amount_paid / chart_max) * 100)
    earned_bar_height = round(float(total_earned / chart_max) * 100)
    chart_points = [
        {
            "type": "purchase",
            "date": (
                transaction.completed_at or transaction.created_at
            ).date().isoformat(),
            "spent": float(transaction.agreed_price),
            "earned": 0,
        }
        for transaction in purchases
        if transaction.status
        in (Transaction.Status.PENDING_PICKUP, Transaction.Status.COMPLETED)
    ]
    chart_points.extend(
        {
            "type": "sale",
            "date": (transaction.completed_at or transaction.created_at).date().isoformat(),
            "spent": 0,
            "earned": float(transaction.agreed_price),
        }
        for transaction in completed_sales
    )
    return {
        **_seller_dashboard_context(user),
        "profile": _seller_profile(user),
        "active_buyer_tab": "pickups",
        "buyer_summary": {
            "total_saved": total_saved,
            "items_bought": len(purchases),
            "pending_pickups": len(pending),
            "saved_bundles": Bundle.objects.filter(buyer=user)
            .exclude(status=Bundle.Status.CANCELLED)
            .count(),
            "amount_paid": amount_paid,
            "total_earned": total_earned,
            "net_balance": total_earned - amount_paid,
            "items_moved": len(purchases) + len(completed_sales),
            "estimated_value": estimated_value,
            "chart_max": chart_max,
            "spent_bar_height": spent_bar_height,
            "earned_bar_height": earned_bar_height,
            "chart_points": chart_points,
        },
        "buyer_unanswered_inquiries": buyer_unanswered_inquiries,
        "pickup_rows": pickup_rows,
    }


def _buyer_bundles_context(user):
    context = _buyer_pickups_context(user)
    bundles = list(
        Bundle.objects.filter(buyer=user)
        .exclude(status=Bundle.Status.CANCELLED)
        .prefetch_related(
            "bundle_items__listing__seller",
            "bundle_items__listing__item_type__category",
        )
    )
    bundle_rows = []
    for bundle in bundles:
        item_rows = []
        current_total = Decimal("0")
        estimated_value = Decimal("0")
        confirmed_count = 0
        for item in bundle.bundle_items.all():
            item_price = (
                item.final_price
                or item.proposed_bundle_price
                or item.listing_price_snapshot
            )
            reference_value = item.listing.retail_price or item.listing.benchmark_price
            confirmed = item.item_status == item.ItemStatus.ACCEPTED
            confirmed_count += int(confirmed)
            current_total += item_price
            if reference_value is not None:
                estimated_value += reference_value
            item_rows.append(
                {
                    "item": item,
                    "image_url": _pickup_image(item.listing),
                    "price": item_price,
                    "confirmed": confirmed,
                    "status_label": item.get_item_status_display(),
                }
            )
        saved_amount = (
            max(estimated_value - current_total, Decimal("0"))
            if item_rows and all(
                row["item"].listing.retail_price is not None
                or row["item"].listing.benchmark_price is not None
                for row in item_rows
            )
            else None
        )
        total_items = len(item_rows)
        progress_percent = (
            round(confirmed_count / total_items * 100) if total_items else 0
        )
        bundle_rows.append(
            {
                "bundle": bundle,
                "name": f"{bundle.get_space_display()} Move-In Bundle",
                "items": item_rows,
                "target_budget": None,
                "current_total": current_total,
                "saved_amount": saved_amount,
                "confirmed_count": confirmed_count,
                "total_items": total_items,
                "progress_percent": progress_percent,
            }
        )

    context.update(
        {
            "active_buyer_tab": "bundles",
            "bundle_rows": bundle_rows,
        }
    )
    return context


def _purchase_history_rows(transactions):
    rows = []
    for transaction in transactions:
        rows.append(
            {
                "transaction": transaction,
                "image_url": _pickup_image(transaction.listing),
                "purchase_date": transaction.completed_at or transaction.created_at,
            }
        )
    return rows


def _buyer_purchase_history_context(user, search_form=None):
    context = _buyer_pickups_context(user)
    transactions = (
        Transaction.objects.filter(buyer=user, status=Transaction.Status.COMPLETED)
        .select_related("listing", "listing__item_type", "listing__item_type__category", "seller")
        .order_by("-completed_at", "-created_at")
    )
    if search_form is not None and search_form.is_valid():
        query = search_form.cleaned_data["q"]
        for term in query.split():
            transactions = transactions.filter(
                Q(listing__title__icontains=term) | Q(seller__display_name__icontains=term)
            )
    elif search_form is not None:
        transactions = transactions.none()
    history_rows = _purchase_history_rows(transactions)
    context.update(
        {
            "active_buyer_tab": "history",
            "history_rows": history_rows,
            "history_search_form": search_form if search_form is not None else PurchaseHistorySearchForm(),
        }
    )
    return context


def _buyer_watchlist_context(user):
    context = _buyer_pickups_context(user)
    entries = list(
        WatchlistItem.objects.filter(user=user)
        .select_related(
            "listing",
            "listing__seller",
            "listing__item_type",
            "listing__item_type__category",
        )
    )
    listings = []
    for entry in entries:
        listing = entry.listing
        listing.display_image_url = listing.cover_image_url
        listing.reference_value = listing.retail_price or listing.benchmark_price
        listing.discount_percent = discount_percent(
            listing.reference_value, listing.listing_price
        )
        listing.watchlisted_at = entry.created_at
        listings.append(listing)
    context.update(
        {
            "active_buyer_tab": "watchlist",
            "watchlist_candidates": listings,
            "watchlist_categories": sorted(
                {item.item_type.category.category_name for item in listings}
            ),
        }
    )
    return context


@login_required
def profile_overview_view(request):
    """Profile landing page: what needs attention, plus listing counts."""
    return render(request, "marketplace/profile_overview.html", _buyer_pickups_context(request.user))


@login_required
def buyer_watchlist_view(request):
    return render(
        request,
        "marketplace/buyer_watchlist.html",
        _buyer_watchlist_context(request.user),
    )


@login_required
def buyer_purchase_history_view(request):
    return render(
        request,
        "marketplace/buyer_purchase_history.html",
        _buyer_purchase_history_context(
            request.user,
            PurchaseHistorySearchForm(request.POST) if request.method == "POST" else None,
        ),
    )


@login_required
def buyer_purchase_history_csv(request):
    transactions = (
        Transaction.objects.filter(
            buyer=request.user, status=Transaction.Status.COMPLETED
        )
        .select_related("listing", "seller")
        .order_by("-completed_at", "-created_at")
    )
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="moveon-purchase-history.csv"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "Purchase date",
            "Item",
            "Seller",
            "Final price",
            "Estimated retail/reference price",
            "Estimated savings",
            "Transaction status",
        ]
    )
    for transaction in transactions:
        reference_value = _transaction_reference_value(transaction)
        purchase_date = transaction.completed_at or transaction.created_at
        writer.writerow(
            [
                purchase_date.date().isoformat(),
                transaction.listing.title,
                transaction.seller.display_name or transaction.seller.username,
                transaction.agreed_price,
                reference_value or "",
                _transaction_savings(transaction) if reference_value is not None else "",
                transaction.get_status_display(),
            ]
        )
    return response


@login_required
def buyer_pickups_view(request):
    return render(
        request,
        "marketplace/buyer_pickups.html",
        _buyer_pickups_context(request.user),
    )


@login_required
def buyer_bundles_view(request):
    return render(
        request,
        "marketplace/buyer_saved_bundles.html",
        _buyer_bundles_context(request.user),
    )
