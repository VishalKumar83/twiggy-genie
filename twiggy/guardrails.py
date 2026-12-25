"""The single safety check for a dish: does it fit this person's diet and allergies?"""

from functools import lru_cache

from .profile import normalise_allergens

ALLOWED = {
    "nonveg": lambda dish: True,
    "eggetarian": lambda dish: dish.veg_type != "nonveg",
    "veg": lambda dish: dish.veg_type == "veg",
    "jain": lambda dish: dish.veg_type == "veg" and dish.jain_friendly,
}


@lru_cache(maxsize=1000)
def _to_avoid(allergens: tuple[str, ...]) -> list[str]:
    """Read again here, so an allergy saved as "peanut allergy" protects as well as one saved as "peanut"."""
    return normalise_allergens(allergens)


def violations(user, dish, extra_allergens=()) -> list[dict]:
    """Returns the reasons this user may not have this dish. An empty list means it is safe.

    Search, menu, add, preview and place all call this, so no route into an order skips it.
    `extra_allergens` can only make the check stricter.
    """
    problems = []
    name = dish.name.lower()

    hits = []
    for allergen in _to_avoid((*user.allergens, *extra_allergens)):
        # Checking the name too covers wrong labels, and allergens the dataset does not track, such as fish.
        if allergen in dish.allergens or allergen.replace("_", " ") in name:
            hits.append(allergen.replace("_", " "))
    if hits:
        problems.append({"code": "ALLERGEN", "message": f"{dish.name} contains {', '.join(hits)}."})

    if not ALLOWED[user.diet](dish):
        problems.append({"code": "DIET", "message": f"{dish.name} does not fit a {user.diet} diet."})

    return problems
