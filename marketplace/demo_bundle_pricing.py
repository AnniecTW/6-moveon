"""Repeatable local demo pricing profiles shared by the existing seed commands."""

import hashlib
from datetime import timedelta
from decimal import Decimal

from bundles.pricing import urgent_floor


def seed_bundle_pricing(listing):
    """Fill a known seed listing once; keep seller edits and dates on reruns."""
    metadata = listing.valuation_metadata or {}
    if metadata.get("bundle_demo_pricing"):
        return False
    identity = f"{listing.seller.username}:{listing.title}"
    profile = hashlib.sha256(identity.encode()).digest()
    listing.bundle_discount_speed = ("CONSERVATIVE", "MODERATE", "AGGRESSIVE")[profile[0] % 3]
    listing.sell_no_matter_what = bool(profile[1] % 2)
    if listing.minimum_price is None:
        listing.minimum_price = (listing.listing_price * Decimal("0.70")).quantize(Decimal("0.01"))
    if listing.move_out_date is None:
        listing.move_out_date = listing.created_at.date() + timedelta(days=(7, 14, 21, 28)[profile[2] % 4])
    if listing.sell_no_matter_what:
        listing.urgent_floor_percentage = (Decimal("10"), Decimal("15"), Decimal("20"), Decimal("25"))[profile[3] % 4]
        listing.urgent_minimum_price = urgent_floor(listing.original_listing_price, listing.urgent_floor_percentage)
    listing.valuation_metadata = {**metadata, "bundle_demo_pricing": "room-v4"}
    listing.save()
    return True
