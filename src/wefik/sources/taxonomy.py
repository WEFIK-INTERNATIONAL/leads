"""Map source categories (Overture taxonomy, OSM tags, Foursquare labels) to the 8 WEFIK categories.

Returns None for anything that is not a small-business target (banks, temples, government, parks...).
Those candidates go to Rejected with reason "Not a target category" - never silently dropped.
Rules are checked in order; the first match wins. Tokens are lower-case, '_' separated.
"""
from __future__ import annotations

import re

# (category, tokens that indicate it). Order matters: more specific first.
RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Pet Care", ("veterinarian", "animal_or_pet_service", "animal_and_pet_store", "pet_store", "pet_groomer",
                  "pet_service", "pet_boarding", "animal_hospital", "veterinary", "pet")),
    ("Spas & Wellness", ("spa", "day_spa", "massage", "wellness_service", "gym", "fitness_studio",
                         "sport_or_fitness_facility", "yoga_studio", "fitness_centre", "fitness_center",
                         "complementary_and_alternative_medicine", "ayurveda", "sports_centre")),
    ("Salons & Beauty", ("beauty_salon", "hair_salon", "nail_salon", "barber", "barber_shop", "personal_or_beauty_service",
                         "makeup_artist", "beauty", "hairdresser", "cosmetics", "tattoo")),
    ("Healthcare", ("dental_clinic", "dentist", "doctor", "clinic", "hospital", "health_care", "medical_service",
                    "specialized_health_care", "diagnostics_imaging_or_lab_service", "physical_medicine_and_rehabilitation",
                    "vision_or_eye_care_clinic", "pediatric_clinic", "outpatient_care_facility",
                    "primary_care_or_general_clinic", "behavioral_or_mental_health_clinic", "physiotherapist",
                    "reproductive_perinatal_and_womens_care", "optician", "healthcare", "dermatologist")),
    ("Education", ("tutoring_service", "preschool", "specialty_school", "educational_service", "driving_school",
                   "language_school", "music_school", "kindergarten", "school", "college_university", "education",
                   "place_of_learning", "high_school", "elementary_school", "coaching", "training_centre")),
    ("Restaurants & Cafes", ("restaurant", "cafe", "coffee_shop", "casual_eatery", "fast_food_restaurant", "bakery",
                             "smoothie_juice_bar", "non_alcoholic_beverage_venue", "food_service", "food_truck_stand",
                             "ice_cream", "dessert", "fast_food", "food_court", "eat_and_drink")),
    ("Shops & Retail", ("fashion_and_apparel_store", "electronics_store", "hardware_home_and_garden_store",
                        "food_and_beverage_store", "specialty_store", "flowers_and_gifts_store", "sporting_goods_store",
                        "arts_crafts_and_hobby_store", "books_music_and_video_store", "personal_care_and_beauty_store",
                        "toys_and_games_store", "office_supply_store", "convenience_store", "second_hand_store",
                        "jewelry_store", "furniture_store", "optical_store", "clothes", "shoes", "jewelry", "gift",
                        "furniture", "mobile_phone", "computer", "supermarket", "shop", "retail", "store", "shopping")),
]

# Never targets, even if a later token would match (e.g. "hospital" inside a government campus).
EXCLUDE = ("bank_or_credit_union", "atm", "government_office", "police_station", "place_of_worship",
           "hindu_place_of_worship", "christian_place_of_worship", "muslim_place_of_worship", "religious_organization",
           "park", "lake", "airport", "train_station", "bus_station", "public_utility", "monument", "historic_site",
           "political_organization", "shopping_mall", "warehouse_club_store", "department_store", "gas_station",
           "parking", "apartment", "ev_charging_station", "public_transit_facility_or_service")

_split = re.compile(r"[^a-z0-9]+")


def tokens(*values: object) -> list[str]:
    out: list[str] = []
    for v in values:
        if v is None:
            continue
        if isinstance(v, (list, tuple)):
            out.extend(tokens(*v))
            continue
        s = str(v).strip().lower()
        if s:
            out.append(s.replace(" ", "_").replace("-", "_").replace("&", "and"))
    return out


def map_tokens(toks: list[str]) -> str | None:
    tset = set(toks)
    if tset & set(EXCLUDE):
        return None
    for cat, keys in RULES:
        if tset & set(keys):
            return cat
    # weaker: substring match on words, e.g. "Hair Salons" (FSQ) -> hair_salons
    words = set()
    for t in toks:
        words.update(w for w in _split.split(t) if w)
    for cat, keys in RULES:
        for k in keys:
            if "_" not in k and (k in words or (k + "s") in words):
                return cat
    return None


def overture_category(basic_category: str | None, taxonomy: dict | None) -> str | None:
    tx = taxonomy or {}
    return map_tokens(tokens(basic_category, tx.get("primary"), tx.get("hierarchy")))


OSM_KEYS = ("amenity", "shop", "healthcare", "craft", "leisure", "office", "beauty")


def osm_category(tags: dict) -> str | None:
    toks = []
    for k in OSM_KEYS:
        if k in tags:
            toks += tokens(tags[k])
            if k == "shop" and tags[k] not in ("beauty", "hairdresser", "pet", "optician"):
                toks.append("shop")
    if tags.get("amenity") in ("place_of_worship", "bank", "atm", "townhall", "police", "fuel", "parking"):
        return None
    return map_tokens(toks)


def fsq_category(labels: list[str] | None) -> str | None:
    """FSQ labels look like 'Retail > Health and Beauty Store > Cosmetics Store'."""
    toks: list[str] = []
    for lab in labels or []:
        toks += tokens([p.strip() for p in str(lab).split(">")])
    return map_tokens(toks)
