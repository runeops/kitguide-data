"""The one display_name fallback for the App exchange builders (cooldowns_exchange and raid_readiness_exchange call
it, so the rule cannot drift). Pure: no I/O and no import from waypoint/."""
from __future__ import annotations


def display_name(person) -> str:
    """The saved display_name when it is non-empty text, else the non-empty text parts of name and surname, in that
    order, joined by one space ("" when neither: the exchange schema's minLength then refuses it). A missing key is
    the same as an empty one. As saved: no trim, no case change."""
    saved = person.get("display_name")
    if isinstance(saved, str) and saved:
        return saved
    return " ".join(part for part in (person.get("name"), person.get("surname")) if isinstance(part, str) and part)
