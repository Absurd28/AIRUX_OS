"""The user's reminders and events in the vault: which ones are still to come, on a day, or meant by a few words.

A schedule item has its (next) time in event_time. meta: type (reminder or event), repeat (daily, weekdays, weekly),
all_day, fired (when a reminder was given).
"""
from __future__ import annotations

import datetime as dt
import re

from .memory.vault import Item, Vault
from .tools.match import stem, words
from .when import DAYS, When, spoken

EARLY = dt.timedelta(minutes=15)                    # an event is announced this long before it starts
NOT_ABOUT = frozenset("reminder reminders remind event events alarm alarms schedule cancel delete remove one ones please oclock am pm "
                      "at appointment entry calendar next upcoming all every everything hey aira".split())


def at(i: Item) -> dt.datetime:
    return dt.datetime.fromisoformat(i.event_time)


def when_of(i: Item) -> When:
    return When(at(i), bool(i.meta.get("all_day")), i.meta.get("repeat") or "")


def is_reminder(i: Item) -> bool:
    return i.meta.get("type") == "reminder"


def every(vault: Vault) -> list[Item]:
    return [i for i in vault.by_kind("schedule", order="event_time, id") if i.event_time]


def still_open(vault: Vault) -> list[Item]:
    """What is still to come: a reminder not given yet, or an event that is not over."""
    now = vault.clock()
    return [i for i in every(vault) if (is_reminder(i) and not i.meta.get("fired"))
            or (not is_reminder(i) and (at(i) >= now or i.meta.get("all_day") and at(i).date() >= now.date()))]


def on(vault: Vault, day: dt.date) -> list[Item]:
    """Everything on a day, repeating ones on every day they fall on."""
    out = []
    for i in every(vault):
        w = when_of(i)
        again = w.repeat and day > w.at.date() and (w.repeat == "daily" or w.repeat == "weekdays" and day.weekday() < 5
                                                    or w.repeat == "weekly" and day.weekday() == w.at.weekday())
        if w.at.date() == day or again:
            out.append(i)
    return sorted(out, key=lambda i: (not i.meta.get("all_day"), at(i).time()))


def find(vault: Vault, what: str) -> list[Item]:
    """The open ones that can be meant: by their words, else by their time ("my 9 pm reminder"), else all if nothing was named."""
    items = still_open(vault)
    only = "event" if re.search(r"\bevents?\b", what, re.I) else "reminder" if re.search(r"\b(?:reminders?|alarms?)\b", what, re.I) else ""
    named = [w for w in words(what) if w not in NOT_ABOUT]
    if not named:
        return [i for i in items if not only or i.meta.get("type") == only]
    want = {stem(w) for w in named}
    if hits := [i for i in items if want <= {stem(w) for w in words(i.text)}]:
        if of_kind := [i for i in hits if i.meta.get("type") == only]:
            return of_kind
        first = [i for i in hits if not is_reminder(i)]     # "my exam" is the exam, not the reminder about it
        return first if len(first) == 1 and all(i.text.lower() == first[0].text.lower() for i in hits) else hits
    now = vault.clock()

    def said(i: Item) -> set[str]:
        return {stem(w) for w in re.findall(r"\w+", f"{spoken(when_of(i), now)} {DAYS[at(i).weekday()]}".lower())} | {stem(w) for w in words(i.text)}
    return [i for i in items if want <= said(i)]
