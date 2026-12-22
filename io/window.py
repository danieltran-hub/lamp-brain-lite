"""How long the microphone stays open to the cloud: a bounded listening window.

Before this, every sound taken for speech added 20 s with no limit, and one follow-up
window stayed open for 131 s. Now `hard` is fixed when the window opens."""

from __future__ import annotations


def sentence_over(text: str) -> bool:
    """Whether what was heard sounds finished. The speech service punctuates, so "And", "It's" or
    "What are you seeing now," is someone taking a breath, not someone done."""
    text = text.strip()
    return text.endswith((".", "?", "!")) and not text.endswith("...")


class Window:
    def __init__(self, now: float, first_s: float, max_s: float):
        self.hard = now + max_s
        self.until = min(self.hard, now + first_s)

    def _extend(self, now: float, s: float) -> None:
        self.until = min(self.hard, max(self.until, now + s))

    def sound(self, now: float) -> None:  # maybe speech: let a sentence begin
        self._extend(now, 2.0)

    def words(self, now: float) -> None:  # real words: let it finish
        self._extend(now, 4.0)

    def breath(self, now: float) -> None:  # stopped mid-sentence: wait for the rest, not for long
        self.until = min(self.hard, now + 2.5)

    def left(self, now: float) -> float:
        return max(0.0, self.until - now)
