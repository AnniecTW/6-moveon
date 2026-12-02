# MoveOn pricing: logic overview

MoveOn has three implemented pricing features. Initial pricing helps a seller
choose an asking price; move-out pricing recommends changes to that public price;
bundle pricing proposes an item price for a particular bundle purchase.

## 1. Initial listing price recommendation

The seller enters a title and chooses an item type. Semantic matching suggests
up to five relevant types supported by historical records or active MoveOn
listings. The seller confirms a type or chooses None. Similar wording helps find
a type; it does not establish a price by itself.

The price guide uses the median of comparable observations for the confirmed
category and item type. Condition and brand refine the match when enough records
exist. A guide can appear before condition is chosen, but condition is required
to save the listing.

| Historical evidence | Price guide |
|---|---|
| At least 8 matching type-and-condition records | Matched median; a supported brand match or condition adjustment may refine it. |
| At least 10 same-type records without a stronger supported match | Unadjusted type median, where the selected condition permits this fallback. |
| Too few close matches | Provisional median with a VERY LOW evidence warning and the reference count; no invented condition discount. |
| No same-type records | No historical numeric guide. |

Supported historical guides show the middle 50% of observed prices. Sparse guides
omit that range. The historical source contains 2023 US-wide observations, not
verified local sales, so even supported results have LOW evidence. Regression
is not used for live price guides.

Active MoveOn asking prices provide another source. The engine prefers the same
condition when available, takes one recent listing per seller, and excludes the
listing being edited, drafts, and inactive listings. Three distinct sellers are
needed to replace an available historical guide. If no historical guide exists,
even one active comparable can provide a clearly warned provisional reference.
These live guides have VERY LOW evidence because asking prices are not sale prices.

The seller can accept, edit, or decline the recommendation. The server recalculates
on save and protects the normal minimum when applying an accepted initial guide.
The seller's entered asking price does not determine the historical benchmark.

Implementation: [historical pricing](../../marketplace/pricing/initial.py),
[live comparables](../../marketplace/pricing/inventory.py), and
[type matching](../../marketplace/pricing/semantic.py).

## 2. Move-out deadline pricing

Move-out pricing proposes progressively lower public listing prices as the
seller's deadline approaches. It saves a starting price, selling window, floor,
and curve settings, so later calculations do not repeatedly compound markdowns
from an already reduced price. A listing entering the final 30 days uses a
window that starts at least 30 days before move-out; an earlier schedule can
span a longer selling period.

For starting price `B`, floor `F`, and elapsed fraction `e` of the saved window:

```text
suggested price = F + (B - F) * (1 - e^gamma)
```

The default exponent is 2 for normal selling and 1.2 for Sell no matter what.
A smaller exponent produces earlier, deeper reductions. Normal selling uses the
normal minimum. Urgent selling uses its saved urgent dollar floor; when a seller
saves a percentage choice through the listing form, that percentage of the saved
original listing price supplies this urgent floor.

The curve never recommends increasing the current price. Only available active
listings qualify; reserved, sold, and otherwise unavailable items are excluded.
Changes to dates or pricing terms invalidate outdated recommendations and
recalculate the schedule.

**The current standalone workflow requires seller review.** Sellers accept,
decline, or enter their own lower price. A price below the normal minimum needs
Sell no matter what and separate explicit approval, and cannot cross the urgent
floor. Bundle authorization does not remove this standalone approval step.

Sellers can request a suggestion from My Listings. The evaluation command also
creates private reminders at 30, 21, 14, 7, and 3 days remaining when a lower
proposal exists. Running it daily requires a scheduler; it does not automatically
apply listing markdowns.

Implementation: [deadline pricing](../../marketplace/pricing/deadline.py).

## 3. Bundle discounts

A seller must enable Participation in bundle sale. The item then receives a
proposed discount wherever there is room above its authorized floor. There is
no separate per-item discount cap and no fixed 2%-8% range. Historical benchmark
evidence does not gate bundle discounts.

### Authorized floor

| Seller setting | Bundle price hard stop |
|---|---|
| Normal selling | Seller's normal minimum. |
| Sell no matter what with a percentage selected | Selected percentage of the saved original listing price. |

The urgent choices are 10%, 15%, 20%, 25%, or a custom percentage greater than zero
and at most 100%. The form defaults to 20% and previews the dollar amount. This
percentage is the portion of the original price retained, not the discount.
For example, 20% of an original $100 listing gives a $20 hard stop. It replaces
the normal minimum for bundle pricing, even if it is above that minimum.

The original price stays fixed after the first save; later edits and markdowns
do not shrink this reference. Percentage floors round upward to the nearest cent.
An item already at or below its applicable floor is left unchanged. A legacy
urgent flag without a selected percentage does not authorize crossing the normal
minimum.

### Discount speed and calculation

Discount speed is available to both normal and urgent sellers. It controls when
discounts grow; the urgent setting independently controls the floor.

| Speed | Exponent | Behavior |
|---|---:|---|
| Conservative | 3 | Keeps prices higher longer. |
| Moderate, the default | 2 | Intermediate reductions. |
| Aggressive | 1 | Larger reductions earlier. |

Using the current asking price `L`, applicable floor `F`, and progress `e` through
the final 30 days before move-out:

```text
e = clamp((30 - days until move-out) / 30, 0, 1)
room = max(0, L - F)
discount = min(room, max($0.01, round_to_cents(room * e^gamma)))
proposed bundle price = L - discount
```

Without a move-out date, or before the window starts, only a one-cent opening
discount applies where permitted. At move-out, all speeds reach the authorized
floor. For a $100 item with a $50 floor and 15 days remaining, proposed prices are
$93.75 Conservative, $87.50 Moderate, and $75 Aggressive.

The calculation starts from the current asking price, including accepted move-out
markdowns. It does not reduce the public listing price or compound discounts on
repeated bundle visits. The bundle total is the sum of individual item proposals;
there is no bundle-wide target allocation or linear programming step.

### Buyer and seller flow

Budget, Best Value, and Premium screens show proposed item prices, listed prices,
savings, and tier totals. Swap candidates also show proposed prices. AI selects
listings; deterministic pricing supplies the quotes. Existing tier-selection
ranking criteria are unchanged.

Discount speed appears directly below bundle participation only when checked.
The lowest bundle price selector appears below Sell no matter what only when
both checkboxes are checked.

The summary and request submission recalculate current prices. Each seller still
accepts or declines the sale request in Messages, but an authorized urgent bundle
price needs no additional approval to cross the normal minimum. Acceptance
rechecks availability and pricing terms before creating the transaction. Changed
prices, dates, floors, speeds, or time-dependent discounts require a fresh quote.

Implementation: [bundle pricing](../../bundles/pricing.py).

## Demo data and interpretation

The existing seed commands reproduce the local pricing examples:

```text
python manage.py seed_demo_data
python manage.py seed_featured_bundles
python manage.py seed_bundle_inventory
```

They provide 43 demo listings with varied discount speeds, normal and urgent
modes, percentage floors, and move-out dates. Profiles are deterministic, and
reruns preserve later edits and existing dates. The separate search evaluation
catalogue retains its original non-bundle eligibility.

Evidence thresholds, curve exponents, the 30-day bundle window, and percentage
defaults are product rules, not proven optimal prices or guarantees of a sale.
Real completed-sale outcomes are needed to evaluate and tune them.
