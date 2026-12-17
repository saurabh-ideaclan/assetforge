"""Gemini TTS voices, the vocal tags a picture book may use, and the owner's locked voice cast.

Facts from aistudio.google.com/docs/speech-generation (2026-12-16): 30 prebuilt voices; 3.8 reads `text` word for word,
so delivery goes in a per-part `style`; inline vocal tags use angle brackets (`<giggle>`) at the exact word.
The cast is a YAML file the owner keeps (Fablewood `voice_lab/voice_locks.yaml`), registered per library in
`<home>/voice_cast.json`. A book's voice is only ever picked from it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from assetforge.errors import InvalidInputError, NotFoundError
from assetforge.story.project import write_atomic

DEFAULT_MODEL = "gemini-3.8-flash-tts"
MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")
TOKENS_PER_SECOND = 25  # audio tokens per second of output (documented)

VOICES: dict[str, str] = {
    "Zephyr": "Bright", "Puck": "Upbeat", "Charon": "Informative", "Kore": "Firm", "Fenrir": "Excitable",
    "Leda": "Youthful", "Orus": "Firm", "Aoede": "Breezy", "Callirrhoe": "Easy-going", "Autonoe": "Bright",
    "Enceladus": "Breathy", "Iapetus": "Clear", "Umbriel": "Easy-going", "Algieba": "Smooth", "Despina": "Smooth",
    "Erinome": "Clear", "Algenib": "Gravelly", "Rasalgethi": "Informative", "Laomedeia": "Upbeat", "Achernar": "Soft",
    "Alnilam": "Firm", "Schedar": "Even", "Gacrux": "Mature", "Pulcherrima": "Forward", "Achird": "Friendly",
    "Zubenelgenubi": "Casual", "Vindemiatrix": "Gentle", "Sadachbia": "Lively", "Sadaltager": "Knowledgeable",
    "Sulafat": "Warm",
}  # fmt: skip

# Every tag Google documents, sorted for 4–8 year olds. Unknown tags are refused (their behaviour isn't documented).
FREE_TAGS = {"giggle", "laugh", "laughter", "chuckle", "chuckles", "gasp", "sigh", "sighs", "yawn", "whispers",
             "whispering", "cheer", "phew", "pff", "short pause", "long pause", "breath", "exhales", "sneeze",
             "snicker", "tsk"}  # fmt: skip
CARE_TAGS = {"cry", "sob", "whimper", "groan", "growl", "grr", "hiss", "shout", "snort", "pant", "cough",
             "throat-clearing", "grunt"}  # fmt: skip
NEVER_TAGS = {"scream", "shriek", "cackle", "moan", "heavy breath", "argh"}
MAX_TAGS_PER_PAGE = 2
TAG = re.compile(r"<([^<>]+)>")


def voice_name(name: str) -> str:
    for v in VOICES:
        if v.lower() == name.strip().lower():
            return v
    raise InvalidInputError(f"Unknown voice {name!r}", allowed=list(VOICES))


# ---------------------------------------------------------------------- the locked cast


def _pointer(home: Path) -> Path:
    return Path(home) / "voice_cast.json"


def cast_file(home: Path) -> Path | None:
    try:
        path = Path(json.loads(_pointer(home).read_text())["file"])
    except (OSError, ValueError, KeyError):
        return None
    return path if path.is_file() else None


def register_cast(home: Path, file: Path) -> Path:
    file = Path(file).expanduser().resolve()
    load_cast_file(file)  # refuse a broken file up front
    write_atomic(_pointer(home), json.dumps({"file": str(file)}, indent=2) + "\n", backup=False)
    return file


def load_cast_file(file: Path) -> list[dict[str, Any]]:
    try:
        data = yaml.safe_load(Path(file).read_text()) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise InvalidInputError(f"Can't read the voice cast {file}: {exc}") from exc
    out = []
    for entry in data.get("voices") or []:
        name = voice_name(str(entry.get("voice", "")))
        out.append({"voice": name, "descriptor": VOICES[name], "role": entry.get("role") or "narrator",
                    "fits": [str(f) for f in entry.get("fits") or []], "base_style": str(entry.get("base_style") or "")})  # fmt: skip
    if not out:
        raise InvalidInputError(f"{file} locks no voices", hint="Add a `voices:` list (see NARRATION_TTS_PLAN §3.4)")
    return out


SAMPLE_TYPES = (".wav", ".m4a", ".mp3")


def sample(home: Path, voice: str) -> Path | None:
    """A voice's audition clip, from the `samples:` folder the cast file names (relative to the file)."""
    file = cast_file(home)
    if not file:
        return None
    try:
        folder = (yaml.safe_load(file.read_text()) or {}).get("samples")
    except (OSError, yaml.YAMLError):
        return None
    if not folder:
        return None
    root = (file.parent / str(folder)).resolve()
    name = voice_name(voice)
    for path in sorted(root.glob("*")) if root.is_dir() else []:
        if path.suffix in SAMPLE_TYPES and (path.stem == name or path.stem.endswith(f"__{name}")):
            return path
    return None


def cast(home: Path) -> list[dict[str, Any]]:
    """The locked cast, or [] when none is registered yet."""
    file = cast_file(home)
    return load_cast_file(file) if file else []


def require_in_cast(home: Path, voice: str) -> dict[str, Any]:
    name = voice_name(voice)
    locked = cast(home)
    if not locked:
        raise NotFoundError("No voice cast is locked yet", hint="Run `assetforge tts cast --file voice_locks.yaml`")
    for entry in locked:
        if entry["voice"] == name:
            return entry
    raise InvalidInputError(f"{name} is not in the locked cast", allowed=[e["voice"] for e in locked])
