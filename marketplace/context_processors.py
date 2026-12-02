"""Shared navigation state for every marketplace template."""

from .auth_backend import has_campus_access
from .models import ContentReport


def _choices(reasons):
    return [{"value": reason.value, "label": reason.label} for reason in reasons]


def campus_access(request):
    allowed = request.user.is_authenticated and has_campus_access(request.user)
    context = {"campus_access": allowed}
    if allowed:
        context["report_reasons"] = {
            "listing": _choices(ContentReport.LISTING_REASONS),
            "message": _choices(ContentReport.MESSAGE_REASONS),
        }
    return context
