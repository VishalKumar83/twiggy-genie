"""Who the customer is: city, address, diet, allergens and budget."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

DIETS = ["veg", "jain", "eggetarian", "nonveg"]

CITIES = {  # city centre as (lat, lng), used when the user gives no exact position
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}


@dataclass
class User:
    id: str
    email: str | None
    name: str
    city: str
    address: str
    lat: float
    lng: float
    diet: str
    allergens: list[str]
    budget: int | None


# Allergens the dataset labels. Anything else can only be matched by dish name.
TRACKED_ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"]

# Other words for them, English and Hindi. A plural "s" is understood too.
_ALLERGEN_WORDS = {
    ("peanut",): "peanut, peanut butter, groundnut, ground nut, moongphali, mungfali, mungphali, singdana",
    ("tree_nut",): "tree nut, treenut, cashew, cashew nut, cashewnut, almond, almond milk, walnut, pistachio, pista, "
    "hazelnut, pecan, macadamia, kaju, badam, akhrot",
    ("peanut", "tree_nut"): "nut",
    ("dairy",): "dairy, milk, lactose, casein, whey, paneer, cheese, butter, buttermilk, ghee, curd, cream, malai, "
    "yogurt, yoghurt, doodh, dahi, khoya",
    ("gluten",): "gluten, wheat, maida, atta, semolina, sooji, suji, rava, barley, rye, celiac, coeliac",
    ("soy",): "soy, soya, soybean, soya bean, soy milk, tofu, edamame",
    ("egg",): "egg, anda, ande",
    (
        "shellfish",
    ): "shellfish, shell fish, prawn, shrimp, crab, lobster, crustacean, squid, oyster, clam, mussel, jhinga",
    ("shellfish", "fish"): "seafood, sea food",
}
_ALLERGEN_ALIASES = {word: names for names, words in _ALLERGEN_WORDS.items() for word in words.split(", ")}
# The longest words come first, so "cashew nut" is not read as "nut".
_ALLERGEN = re.compile(rf"\b({'|'.join(sorted(_ALLERGEN_ALIASES, key=len, reverse=True))})s?\b")


def normalise_allergens(names: Iterable[str]) -> list[str]:
    """["Groundnuts", "milk allergy"] becomes ["dairy", "peanut"]. A word it does not know is kept as it is."""
    found = set()
    for name in names:
        for part in re.split(r"[,;/&+]|\band\b", name.lower()):
            text = " ".join(re.findall(r"[^\W_]+", part))
            known = _ALLERGEN.findall(text)
            for word in known:
                found.update(_ALLERGEN_ALIASES[word])
            if text and not known and text not in ("none", "no", "nil", "na"):
                found.add(text.replace(" ", "_"))
    return sorted(found)


def unlabelled(allergens: Iterable[str]) -> str:
    """The allergens no dish is labelled for, such as "sesame", as text. Empty if there are none."""
    return ", ".join(a.replace("_", " ") for a in allergens if a not in TRACKED_ALLERGENS)


_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "jain": "jain", "egg": "eggetarian", "eggetarian": "eggetarian",
    "nonveg": "nonveg", "non-veg": "nonveg", "non_veg": "nonveg", "non veg": "nonveg",
}  # fmt: skip
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}
_CITY_ALIASES |= {city.lower(): city for city in CITIES}


def _diet(value: str) -> str:
    if value.strip().lower() not in _DIET_ALIASES:
        raise ValueError(f"must be one of {', '.join(DIETS)}")
    return _DIET_ALIASES[value.strip().lower()]


def other_city(text: str, city: str) -> str | None:
    """A Twiggy city named in the text, other than the user's own."""
    named = (_CITY_ALIASES[word] for word in _CITY_ALIASES if re.search(rf"\b{word}\b", text.lower()))
    return next((name for name in named if name != city), None)


def _city(value: str) -> str:
    if value.strip().lower() not in _CITY_ALIASES:
        raise ValueError(f"must be one of {', '.join(CITIES)}")
    return _CITY_ALIASES[value.strip().lower()]


def _strip(value):
    return value.strip() if isinstance(value, str) else value


class ProfileInput(BaseModel):
    """Profile fields sent by a client. All optional, so it also describes a partial update."""

    name: Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=80)] | None = None
    address: Annotated[str, BeforeValidator(_strip), Field(min_length=3, max_length=300)] | None = None
    city: Annotated[str, AfterValidator(_city)] | None = None
    diet: Annotated[str, AfterValidator(_diet)] | None = None
    allergens: (
        Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=20), AfterValidator(normalise_allergens)]
        | None
    ) = None
    budget: Annotated[float, Field(ge=1, le=100_000), AfterValidator(round)] | None = None
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None
