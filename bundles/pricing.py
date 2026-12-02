"""Deadline-based bundle incentives within seller-authorized hard stops."""

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from django.utils import timezone


POLICY_VERSION = "bundle-room-v4"
ZERO = Decimal("0.00")
CENT = Decimal("0.01")
WINDOW_DAYS = 30
SPEED_EXPONENTS = {
    "CONSERVATIVE": Decimal("3"),
    "MODERATE": Decimal("2"),
    "AGGRESSIVE": Decimal("1"),
}


def urgent_floor(original_price, percentage):
    """Round up so cent precision never crosses the percentage hard stop."""
    return (Decimal(original_price) * Decimal(percentage) / 100).quantize(CENT, rounding=ROUND_CEILING)


def propose(listing, *, day=None):
    """Discount the current ask; never compound or raise an existing price."""
    day = day or timezone.localdate()
    ask = Decimal(listing.listing_price).quantize(CENT)
    normal_floor = Decimal(listing.minimum_price).quantize(CENT) if listing.minimum_price is not None else None
    percentage = Decimal(listing.urgent_floor_percentage).quantize(CENT) if listing.urgent_floor_percentage is not None else None
    original = Decimal(listing.original_listing_price).quantize(CENT) if listing.original_listing_price is not None else None
    urgent = bool(listing.sell_no_matter_what and percentage is not None
                  and original is not None and original > 0 and 0 < percentage <= 100)
    floor = (urgent_floor(original, percentage) if urgent else
             Decimal(normal_floor).quantize(CENT) if normal_floor is not None else None)
    remaining = (listing.move_out_date - day).days if listing.move_out_date else None
    elapsed = Decimal(max(0, min(WINDOW_DAYS, WINDOW_DAYS - remaining))) / WINDOW_DAYS if remaining is not None else ZERO
    speed = listing.bundle_discount_speed
    gamma = SPEED_EXPONENTS[speed]
    factor = elapsed ** gamma
    room = max(ZERO, ask - floor) if floor is not None and floor >= 0 else ZERO
    capacity = room
    target = max(CENT, (room * factor).quantize(CENT, rounding=ROUND_HALF_UP)) if ask > 0 else ZERO
    discount = min(capacity, target) if listing.bundle_eligible else ZERO
    price = ask - discount
    details = {
        "policy_version": POLICY_VERSION,
        "listing_price": str(ask),
        "minimum_price": str(normal_floor) if normal_floor is not None else None,
        "effective_floor": str(floor) if floor is not None else None,
        "sell_no_matter_what": listing.sell_no_matter_what,
        "urgent_authorized": urgent,
        "urgent_floor_percentage": str(percentage) if percentage is not None else None,
        "original_listing_price": str(original) if original is not None else None,
        "move_out_date": listing.move_out_date.isoformat() if listing.move_out_date else None,
        "bundle_discount_speed": speed,
        "curve_exponent": str(gamma),
        "urgency_factor": str(factor.quantize(Decimal("0.00000001"))),
        "available_room": str(room.quantize(CENT)),
        "eligible_capacity": str(capacity.quantize(CENT)),
        "proposed_discount": str(discount.quantize(CENT)),
        "price": str(price),
    }
    return price, details


def still_valid(item, listing):
    """Changed terms or time-dependent prices require a fresh quote."""
    price, details = propose(listing)
    return (bool(item.discount_calculation)
            and item.listing_price_snapshot == listing.listing_price
            and item.proposed_bundle_price == price
            and item.discount_calculation == details
            and listing.bundle_eligible)
