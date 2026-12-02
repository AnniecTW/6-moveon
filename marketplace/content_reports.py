"""JSON endpoints that let signed-in campus users report a listing or a message."""

import json
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from messaging.models import Message
from .models import ContentReport, Listing

MAX_DETAILS = 500
MAX_REPORTS_PER_DAY = 20


def _error(message, status=400):
    return JsonResponse({"error": message}, status=status)


def _payload(request, allowed_reasons):
    """Return (reason, details) or an error response."""
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return None, _error("Send the report as JSON.")
    reason = data.get("reason")
    if reason not in allowed_reasons:
        return None, _error("Choose a reason for the report.")
    details = data.get("details") or ""
    if not isinstance(details, str) or len(details) > MAX_DETAILS:
        return None, _error(f"Keep the details under {MAX_DETAILS} characters.")
    recent = ContentReport.objects.filter(
        reporter=request.user, created_at__gte=timezone.now() - timedelta(days=1),
    ).count()
    if recent >= MAX_REPORTS_PER_DAY:
        return None, _error("You've sent a lot of reports today. Please try again tomorrow.", 429)
    return (reason, details.strip()), None


def _save(request, reason, details, **target):
    try:
        with transaction.atomic():
            ContentReport.objects.create(reporter=request.user, reason=reason, details=details,
                                         **target)
    except IntegrityError:
        return JsonResponse({"reported": True, "alreadyReported": True})
    return JsonResponse({"reported": True}, status=201)


@login_required
@require_POST
def report_listing(request, primary_key):
    listing = get_object_or_404(Listing, pk=primary_key, status=Listing.Status.ACTIVE)
    if listing.seller_id == request.user.pk:
        return _error("You can't report your own listing.", 403)
    values, problem = _payload(request, ContentReport.LISTING_REASONS)
    if problem:
        return problem
    reason, details = values
    return _save(request, reason, details, listing=listing, snapshot=listing.title)


@login_required
@require_POST
def report_message(request, message_id):
    message = get_object_or_404(
        Message.objects.filter(
            Q(conversation__buyer=request.user) | Q(conversation__seller=request.user)
        ).select_related("conversation"),
        pk=message_id,
    )
    if message.sender_id == request.user.pk:
        return _error("You can't report your own message.", 403)
    values, problem = _payload(request, ContentReport.MESSAGE_REASONS)
    if problem:
        return problem
    reason, details = values
    images = message.images.count()
    snapshot = message.body_text + (f"\n[{images} image(s) attached]" if images else "")
    return _save(request, reason, details, message=message, snapshot=snapshot)
