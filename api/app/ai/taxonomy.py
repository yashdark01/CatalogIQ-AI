"""Controlled canonical product taxonomy and leaf concept keywords for category grounding."""
from __future__ import annotations

# Mapping of controlled category_path -> tuple of leaf/concept keywords that must be evidenced
# in the supplier source text before accepting an AI category prediction.
CANONICAL_CATEGORY_TAXONOMY: dict[str, tuple[str, ...]] = {
    "Electronics > Chargers": ("charger", "chargers", "charging", "gan", "power adapter", "usb-c"),
    "Electronics > Audio": ("headphone", "headphones", "earbud", "earbuds", "speaker", "speakers", "audio", "microphone"),
    "Electronics > Lighting": ("lamp", "lamps", "light", "lighting", "led", "bulb", "lantern"),
    "Electronics > Peripherals": ("mouse", "mice", "keyboard", "keyboards", "webcam", "trackpad", "peripheral", "hub"),
    "Electronics > Networking > Routers": ("router", "routers", "modem", "mesh", "gateway"),
    "Electronics > Kitchen > Kettles": ("kettle", "kettles"),
    "Home & Kitchen > Drinkware": ("bottle", "bottles", "mug", "mugs", "tumbler", "flask", "cup", "drinkware"),
    "Home & Kitchen > Appliances": ("espresso", "coffee", "blender", "toaster", "appliance"),
    "Apparel > Shirts": ("shirt", "shirts", "t-shirt", "tee", "polo"),
    "Apparel > Winter Coats": ("coat", "coats", "jacket", "parka", "winter"),
}
