"""Reading yes, no, allergies and diet from a message, in English and Hinglish. No AI involved."""

import re
from dataclasses import replace

from ..profile import User, normalise_allergens

# Replies that mean yes and nothing else. "Yes but make it two" must not match.
YES = re.compile(
    r"yes|y|yep|yeah|yup|sure|ok|okay|confirm|confirmed|go ahead|do it|place it|place (the |my )?order|order it"
    r"|checkout|check out|confirm (the |my )?order"
    # Hinglish: "haanji", "bilkul", "chalo theek hai", "order kardo", "mangwa lo"
    r"|(haan?|han)( ?ji)?|ji( haan?)?|bilkul|pakka|chalega|(chalo )?(theek|thik|sahi) (hai|h)"
    r"|(order )?(kar ?do|karo)|mangwa ?(do|lo)|bhej ?do"
)
NO = re.compile(
    r"no|n|nope|nah|don'?t|stop|cancel|cancel it|not now|leave it"
    r"|(abhi )?nahin?( chahiye)?|mat (karo|mangwao)|rehne do|(cancel|band) kar(o| ?do)"
)
FILLER = re.compile(r"\b(please|pls|thanks|thank you|genie|bhai|yaar)\b")


def _tidy(message: str) -> str:
    text = FILLER.sub(" ", message.lower())
    return " ".join(re.sub(r"[^a-z' ]+", " ", text).split())


def is_yes(message: str) -> bool:
    if re.search(r"\d", message):
        return False
    text = _tidy(message)
    if YES.fullmatch(text):
        return True
    # "haan kar do", "yes place the order": every part must itself be a yes.
    first, _, rest = text.partition(" ")
    return bool(re.fullmatch(r"yes|haan?|han|haanji|ji|bilkul|ok|okay|sure", first) and YES.fullmatch(rest))


def is_no(message: str) -> bool:
    return bool(NO.fullmatch(_tidy(message)))


# Everyday Hindi words that are not English ones. "do" and "main" are left out, because they are both.
_HINDI = re.compile(
    r"[\u0900-\u097f]|\b(hai|hain|ho|hoon|hun|nahin?|kuch|kuchh|chahiye|chaiye|mangwa\w*|manga\w*|kar(o|na|ke|do)?|mujhe|muje"
    r"|hum\w*|aap\w*|ek|kya|kaun\w*|mein|ke|ka|ki|ko|se|bhi|aur|wal[aie]|ach?ch?[aeh]+|meeth[aie]|mith[aie]|t[ie]+kh[aie]"
    r"|yaar|bhai|haan?|haanji|bilkul|theek|thik|sast[aie]|jaldi|kaise|kitn[aei]|kam|dikha\w*|bata\w*|khan[ae]|bhej\w*"
    r"|lao|dedo|de do|aaj|abhi|mer[aie]|andar|bina|pehl[ai]|doosr[ai]|teesr[ai]|bhook\w*|garam|thanda|liye|raha|rahi)\b"
)


def is_hinglish(message: str) -> bool:
    return bool(_HINDI.search(message.lower()))


_AVOIDABLE = (
    "peanuts?|groundnuts?|moongphali|mungfali|mungphali|tree nuts?|nuts?|cashews?|almonds?|walnuts?|pistachios?"
    "|kaju|badam|dairy|milk|lactose|doodh|gluten|wheat|maida|soya?|eggs?|anda|shellfish|prawns?|shrimps?|crabs?|lobsters?|fish|seafood"
    "|pista|akhrot|jhinga"
)
# "a, b and c". People also join the list with "&", "/" or "+", as in "nuts & dairy" or "nuts/dairy".
_LIST = rf"(?P<list>(?:{_AVOIDABLE})(?:(?:\s*[,&/+]\s*(?:and\s+|or\s+)?|\s+(?:and|or|aur|ya)\s+)(?:{_AVOIDABLE}))*)"
_ALLERGIC = r"(?:allergic to|allergy to|intolerant to)\s+(?:(?:any|all|the)\s+)?"
# After "allergic to" any word counts. "No butter" alone may only be a taste, so butter is not in the list above.
_NOT_AN_ALLERGEN = (
    r"any|all|the\b|some|every|noth|it\b|this|that|these|those|them|certain|spicy|tree\b|sea\b|i\b"
    r"|want|need|love|like|please|can\b|could|would|get|give|show|find|order|looking|prefer|also"
)
_ANYTHING = rf"(?!{_NOT_AN_ALLERGEN})([a-z]+)"
# "can't eat", "don't eat", "cannot have". Phone keyboards often type a curly apostrophe (’), so accept both.
_CANNOT_EAT = r"(?:can[’']?t|cannot|can not|don[’']?t|do not)\s+(?:eat|have|take)"
_AVOID = [
    # Words before the list: "no peanuts", "I can't eat dairy", "intolerant to gluten"
    re.compile(
        rf"\b(?:no|without|avoid|allergic to|allergy to|intolerant to|{_CANNOT_EAT}|bina|minus)\s+(?:(?:any|all|the)\s+)?{_LIST}\b"
    ),
    # A label before the list: "allergy: nuts", "allergies: peanuts, dairy"
    re.compile(rf"\b(?:allergy|allergies)\s*:\s*{_LIST}\b"),
    # Words after the list: "nut-free", "peanut allergic", "lactose intolerant", "doodh nahi"
    re.compile(rf"\b{_LIST}[\s-]*(?:free|allergy|allergies|allergic|intolerant|intolerance|se allergy|nahi|mat)\b"),
    # "doodh wali cheez mat dena", "kaju wala kuch nahi chahiye"
    re.compile(rf"\b{_LIST}\s+wal[aie]\s+(?:[a-z]+\s+){{0,2}}(?:nahin?|mat)\b"),
]


def stated_allergens(message: str) -> list[str]:
    """Allergens the user rules out in their own words. Kept for the rest of the conversation."""
    text = message.lower()
    found = []
    for pattern in _AVOID:
        for match in pattern.finditer(text):
            found += re.findall(_AVOIDABLE, match["list"])
    found += re.findall(rf"\b{_ALLERGIC}{_ANYTHING}", text)
    found += re.findall(rf"\b{_ALLERGIC}[a-z]+(?:\s*,\s*|\s+(?:and|or|aur|ya)\s+){_ANYTHING}", text)
    return normalise_allergens(found)


def without_allergy_words(text: str) -> str:
    """Removes "I can't eat peanuts" and the like, so "peanuts" is not searched for as a dish."""
    for pattern in _AVOID:
        text = pattern.sub(" ", text)
    return text


def stated_diet(message: str) -> str | None:
    text = message.lower()
    if re.search(r"\bjain\b", text):
        return "jain"
    if re.search(r"\b(pure[\s-]veg|shakahari|only veg)\b", text):
        return "veg"
    # "vegetarian", "veg only", "I'm veg", but not "non-vegetarian", "non veg only" or the dish "veg biryani"
    if re.search(r"(?<!non[\s-])\b(vegetarian|veg only)\b", text) or re.search(r"\bi(?: am|[’']?m)\s+veg\b", text):
        return "veg"
    return None


_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def effective_user(user: User, stated: dict) -> User:
    """The profile plus what was said in chat. Chat can make the rules stricter, never looser."""
    diet = max(user.diet, stated["diet"] or user.diet, key=_STRICTNESS.get)
    return replace(user, diet=diet, allergens=sorted({*user.allergens, *stated["allergens"]}))
