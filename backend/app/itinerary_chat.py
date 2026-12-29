"""Resolve narrow conversational requests to stable IDs for review."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from app.planning_contracts import Day, Item, ItineraryView

COMMAND = re.compile(
    r"^(?:(?:in|from|on) (?:the |my |this )?(?:saved )?(?:itinerary|trip|plan)[^,.!?]*,\s*)?"
    r"(?:(?:please|can you|could you|would you)\s+)*"
    r"(?P<action>remove|drop|delete|replace|swap|lock|move)\s+(?P<target>[^.!?\n]+)",
    re.IGNORECASE,
)
EDIT_REFERENCE = re.compile(
    r"\b(?:edit|change|remove|delete|replace|reorder|move|swap|lock)\b.*"
    r"\b(?:saved|itinerary|trip plan)\b",
    re.IGNORECASE,
)
TAIL = re.compile(r"\s+from (?:my|the|this) (?:saved )?(?:trip|itinerary|plan)\s*$", re.IGNORECASE)
PREFERENCE_CHANGE = re.compile(
    r"\b(?:theme|interest|focus|budget|walking limit|time limit)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class ChatEdit:
    action: Literal["remove", "replace", "lock", "reorder"]
    target: str
    replacement: str | None = None
    direction: int = 0


def parse_edit(text: str) -> ChatEdit | None:
    match = COMMAND.match(text.strip())
    if not match:
        return None
    verb = match["action"].lower()
    target = TAIL.sub("", match["target"]).strip(" ,;")
    if PREFERENCE_CHANGE.search(target):
        return None
    if verb in {"replace", "swap"}:
        pair = re.split(r"\s+(?:with|for)\s+", target, maxsplit=1, flags=re.IGNORECASE)
        return ChatEdit("replace", pair[0], pair[1]) if len(pair) == 2 else None
    if verb == "move":
        match = re.fullmatch(r"(.+?)\s+(earlier|later)", target, flags=re.IGNORECASE)
        if not match:
            return None
        return ChatEdit("reorder", match[1], direction=-1 if match[2].lower() == "earlier" else 1)
    return ChatEdit("lock" if verb == "lock" else "remove", target)


def name_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    words = " ".join(re.findall(r"\w+", normalized))
    return words.removeprefix("the ")


def target_visit(trip: ItineraryView, target: str) -> tuple[Day, Item] | None:
    wanted = name_key(target)
    matches = [
        (day, item)
        for day in trip.snapshot.days
        for item in day.items
        if item.kind == "visit" and wanted and name_key(item.name) == wanted
    ]
    return matches[0] if len(matches) == 1 else None
