"""What a person can set, from the control page or by asking the lamp. panel-io keeps it:

  settings/command {any of the keys below}  ->  settings/state {all of them} (latest)

Each component reads settings/state once a second and follows it; nothing needs a restart.
"""

from __future__ import annotations

VOICES = {  # name: (ElevenLabs id, what it is like); each one tried through the relay on 2026-12-22
    "Rachel": ("21m00Tcm4TlvDq8ikWAM", "calm woman, American"),
    "Sarah": ("EXAVITQu4vr4xnSDxMaL", "soft woman, American"),
    "Laura": ("FGY2WhTYpPnrIDTdsKH5", "upbeat woman, American"),
    "Matilda": ("XrExE9yKIg1WjnnlVkGX", "friendly woman, American"),
    "Jessica": ("cgSgspJ2msm6clMCkdW9", "expressive woman, American"),
    "Alice": ("Xb7hH8MSUJpSbSDYk0k2", "clear woman, British"),
    "Lily": ("pFZP5JQG7iQjIQuC4Bku", "warm woman, British"),
    "River": ("SAz9YHcvj6GT2YYXdXww", "neutral, American"),
    "Charlie": ("IKne3meq5aSn9XLyUdCD", "casual man, Australian"),
    "George": ("JBFqnCBsd6RMkjVDRZzb", "warm man, British"),
    "Daniel": ("onwK4e9ZLuTAKqWW03F9", "newsreader, British"),
    "Callum": ("N2lVS1w4EtoT3dr4eOWO", "intense man"),
    "Liam": ("TX3LPaxmHKxFdv7VOQHJ", "young man, American"),
    "Will": ("bIHbv24MWmeRgasZH58o", "easygoing man, American"),
    "Eric": ("cjVigY5qzO86Huf0OWal", "smooth man, American"),
    "Chris": ("iP95p4xoKVk53GoZ742B", "casual man, American"),
    "Brian": ("nPczCjzI2devNBz1zQrb", "deep man, American"),
    "Bill": ("pqHfZKP75CvOlQylNhV4", "older man, American"),
}
LANGUAGES = {"en": "English", "vi": "Vietnamese", "multi": "Several, mixed (not Vietnamese)"}
LIVELINESS = {"calm": 2.0, "normal": 1.0, "lively": 0.5}  # how long between free moments
DEFAULTS = {"volume": 28, "voice": "Rachel", "speed": 1.0, "stability": 0.5, "language": "en", "mic": True,
            "follow_s": 8, "remarks_min": 60, "quiet_from": 22, "quiet_to": 7, "liveliness": "normal"}
RANGES = {"volume": (0, 100), "speed": (0.7, 1.2), "stability": (0.0, 1.0), "follow_s": (0, 20),
          "remarks_min": (0, 1440), "quiet_from": (0, 23), "quiet_to": (0, 23)}
CHOICES = {"voice": VOICES, "language": LANGUAGES, "liveliness": LIVELINESS}


def clean(change: dict) -> dict:
    """The change, checked; ValueError says what is wrong with it."""
    out = {}
    for key, value in change.items():
        if key in RANGES:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                raise ValueError(f"{key} must be a number")
            low, high = RANGES[key]
            value = max(low, min(high, value))
            out[key] = round(float(value), 2) if isinstance(low, float) else int(round(value))
        elif key in CHOICES:
            if value not in CHOICES[key]:
                raise ValueError(f"no {key} {value!r}; have: {', '.join(CHOICES[key])}")
            out[key] = value
        elif key == "mic":
            out[key] = bool(value)
        else:
            raise ValueError(f"no setting {key!r}; have: {', '.join(DEFAULTS)}")
    return out


def current(bus) -> dict:
    m = bus.latest("settings/state")
    return DEFAULTS | ((m.data if m else None) or {})


def is_quiet(hour: float, conf: dict) -> bool:
    a, b = conf["quiet_from"], conf["quiet_to"]
    return hour >= a or hour < b if a > b else a <= hour < b
