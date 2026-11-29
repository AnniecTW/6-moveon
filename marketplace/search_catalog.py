"""Shared data for the 40-listing search catalogue."""

from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parent / "fixtures" / "listings.json"

# Item types for the A6 catalogue (A6 stored only the broad category).
A6_ITEM_TYPES = {
    1: "Chair", 2: "Nightstand", 10: "Sofa", 12: "Bookshelf", 14: "Sofa",
    17: "Coffee Table", 24: "Bookshelf", 26: "Sofa", 27: "Desk", 29: "Dresser",
    33: "Coffee Table", 34: "Dresser", 36: "Coffee Table", 38: "Bookshelf",
    39: "Desk", 3: "Rug", 4: "Curtains", 6: "Lamp", 8: "Curtains", 13: "Vase",
    15: "Planter", 16: "Rug", 19: "Wall Art", 20: "Lamp", 21: "Rug",
    25: "Throw Blanket", 28: "Lamp", 31: "Wall Art", 32: "Lamp", 37: "Pillow",
    40: "Curtains", 5: "Television", 7: "Monitor", 9: "Television",
    18: "Speaker", 22: "Speaker", 30: "Television", 11: "Utensils",
    23: "Microwave", 35: "Microwave",
}
