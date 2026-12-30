"""What counts as a yes, and what never does."""
import pytest

from aira.approval import classify

NAMES = ["Sam", "boss"]


@pytest.mark.parametrize("t", ["Yes.", "yes, do it", "Yes, AIRA.", "Yeah, go ahead!", "Go ahead.", "Yes. Yes."])
def test_yes(t):
    assert classify(t, NAMES) == "yes"


@pytest.mark.parametrize("t", ["No.", "No, don't.", "Nope", "Don’t do it", "Stop!", "Cancel that.", "Never mind.", "No wait, yes", "Wait, yes"])
def test_no(t):
    assert classify(t, NAMES) == "no"


@pytest.mark.parametrize("t", ["", "Yes, but not that one.", "yesterday", "Okay.", "Thank you.", "you", "Sure.", "Yes, delete the other one",
                               "He said yes.", "Did I say yes?", "Yes or no?", "open Calculator", "Yes, and close Chrome too"])
def test_neither(t):
    assert classify(t, NAMES) is None
