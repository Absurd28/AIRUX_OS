"""What AIRA can be asked, with sentences that work. The phone app shows this list, and "What can you do?" is answered from it."""
from __future__ import annotations

import re

SKILLS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Your PC", "apps, windows, sound and power", ("Open Dolphin and put it on the left", "Set the volume to 40 percent", "Which programs use the most memory?", "Is my software up to date?", "Lock the screen")),
    ("Files and documents", "find, write, change and undo", ("Find the file budget", "Write a letter asking for two days of leave", "Turn notes.md into a PDF", "Undo that")),
    ("Ideas and memory", "what you want kept", ("Save an idea: a lamp that follows the sun", "Show me my ideas", "What do you know about me?")),
    ("Reminders and calendar", "and things to wait for", ("Remind me at 6 to call home", "What's on tomorrow?", "Move the dentist to Friday at 4", "Tell me when the download is done")),
    ("Looking things up", "with sources, or \"I'm not sure\"", ("Search the web for the height of the Eiffel Tower", "Research solar chargers", "Summarise report.pdf", "Find papers on battery ageing on arXiv")),
    ("Music", "from your Music folder, or Spotify if you have it", ("Play some jazz", "Next song", "Pause the music")),
    ("Code", "your projects, and Claude Code if you have it", ("Open LampShop in AIROX Code", "What changed in LampShop?", "Run the tests in LampShop", "Ask Claude to fix the login bug in LampShop")),
    ("Safety", "Phagos and drivers", ("Scan my Downloads folder for viruses", "Is everything all right with my drivers?")),
    ("Your phone", "with AIROX Connect", ("Send report.pdf to my phone", "Ring my phone")),
)
ASKED = re.compile(r"^\W*(?:(?:hey|hi|ok|okay|so|and|aira|please)\W+)*(?:(?:what|which things) (?:all )?(?:can|could) (?:you do|i ask(?: you)?|you help(?: me)? with)|what are your (?:skills|abilities)|"
                   r"(?:show|tell) me what you can do)(?: for me)?(?:\W+(?:aira|please))*\W*$", re.I)


def as_dicts() -> list[dict]:
    return [{"name": n, "about": a, "examples": list(e)} for n, a, e in SKILLS]


def answer() -> str:
    return "Quite a lot. For example:\n" + "\n".join(f"{n}: \"{e[0]}\"" for n, _, e in SKILLS) + "\nI always ask before anything risky."
