"""TTS providers: Gemini (Batch API + one-off calls) and an offline fake.

Requests are Gemini REST JSON (camelCase): `{"contents": [...parts with speechMetadata.style...], "generationConfig":
{"responseModalities": ["AUDIO"], "speechConfig": {...}}}`, the shape proved by the 2026-12-16 spike. A batch is a
JSONL file (one `{"key", "request"}` per line) uploaded through the Files API; results come back as a JSONL file.
Remote states are normalised to pending|running|succeeded|failed|cancelled|expired.
"""

from __future__ import annotations

import base64
import io
import json
import math
import struct
import wave
from pathlib import Path
from typing import Any, Protocol

from assetforge.config import load_settings
from assetforge.errors import ProviderError

OVERRIDE: TTSProvider | None = None  # tests pin a fake here


class TTSProvider(Protocol):
    name: str

    def create_batch(self, model: str, jsonl: Path, display_name: str) -> str: ...
    def find_batch(self, display_name: str) -> str | None: ...
    def batch_state(self, remote: str) -> tuple[str, str | None, str | None]: ...  # (state, output file, error)
    def download(self, file_name: str) -> bytes: ...
    def speak(self, model: str, request: dict[str, Any]) -> tuple[bytes, dict[str, Any]]: ...


def _state(raw: Any) -> str:
    name = str(getattr(raw, "name", raw) or "").upper()
    for prefix in ("JOB_STATE_", "BATCH_STATE_", "JOBSTATE."):
        name = name.removeprefix(prefix)
    return {"SUCCEEDED": "succeeded", "FAILED": "failed", "CANCELLED": "cancelled", "EXPIRED": "expired",
            "RUNNING": "running", "PENDING": "pending", "QUEUED": "pending"}.get(name, "pending")  # fmt: skip


class GeminiTTS:
    name = "gemini"

    def __init__(self, api_key: str) -> None:
        from google import genai

        self.client = genai.Client(api_key=api_key)

    def _wrap(self, what: str, fn: Any) -> Any:
        from google.genai import errors

        try:
            return fn()
        except errors.APIError as exc:  # map to the house kinds: 429 quota/rate, 5xx unavailable, 4xx bad request
            code = getattr(exc, "code", 0) or 0
            kind = "rate_limited" if code == 429 else "unavailable" if code >= 500 else "bad_request"
            raise ProviderError(f"Gemini {what} failed: {exc}", provider="gemini", kind=kind, status=code) from exc

    def create_batch(self, model: str, jsonl: Path, display_name: str) -> str:
        from google.genai import types

        f = self._wrap("upload", lambda: self.client.files.upload(
            file=str(jsonl), config=types.UploadFileConfig(display_name=display_name, mime_type="jsonl")))
        job = self._wrap("batch create", lambda: self.client.batches.create(model=model, src=f.name,
                                                                            config={"display_name": display_name}))
        return str(job.name)

    def find_batch(self, display_name: str) -> str | None:
        for job in self._wrap("batch list", lambda: list(self.client.batches.list())):
            if job.display_name == display_name:
                return str(job.name)
        return None

    def batch_state(self, remote: str) -> tuple[str, str | None, str | None]:
        job = self._wrap("batch get", lambda: self.client.batches.get(name=remote))
        out = getattr(getattr(job, "dest", None), "file_name", None)
        return _state(job.state), out, str(job.error) if job.error else None

    def download(self, file_name: str) -> bytes:
        return bytes(self._wrap("download", lambda: self.client.files.download(file=file_name)))

    def speak(self, model: str, request: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        from google.genai import types

        resp = self._wrap("speech", lambda: self.client.models.generate_content(
            model=model, contents=[types.Content.model_validate(c) for c in request["contents"]],
            config=types.GenerateContentConfig.model_validate(request["generationConfig"])))
        try:
            data = resp.candidates[0].content.parts[0].inline_data.data
        except (AttributeError, IndexError, TypeError) as exc:
            raise ProviderError("Gemini returned no audio", provider="gemini", kind="bad_response") from exc
        usage = resp.usage_metadata.model_dump(mode="json", by_alias=True, exclude_none=True) if resp.usage_metadata else {}
        return bytes(data), usage


# ---------------------------------------------------------------------- offline fake (tests, dry runs)


def tone_wav(seconds: float, rate: int = 24000) -> bytes:
    """A quiet 220 Hz tone as a WAV: stands in for speech offline."""
    n = int(seconds * rate)
    frames = b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * 220 * i / rate))) for i in range(n))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def _fake_response(request: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    words = sum(len(p.get("text", "").split()) for c in request["contents"] for p in c["parts"])
    seconds = round(0.5 + words / 2.5, 2)
    return tone_wav(seconds), {"promptTokenCount": words + 2, "candidatesTokenCount": int(seconds * 25),
                               "totalTokenCount": words + 2 + int(seconds * 25)}  # fmt: skip


class FakeTTS:
    """Batches live in `<dir>/<display>/`. Knobs: `polls_before_done`, `end_state`, `drop`, `fail`, `crash_after_create`."""

    name = "fake"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.polls_before_done = 0
        self.end_state = "succeeded"
        self.drop: set[str] = set()
        self.fail: set[str] = set()
        self.crash_after_create = False
        self.created: list[str] = []

    def create_batch(self, model: str, jsonl: Path, display_name: str) -> str:
        d = self.root / display_name
        d.mkdir(parents=True, exist_ok=True)
        (d / "input.jsonl").write_bytes(Path(jsonl).read_bytes())
        (d / "polls").write_text("0")
        self.created.append(display_name)
        if self.crash_after_create:
            raise KeyboardInterrupt("simulated crash after the batch was created")
        return f"batches/fake-{display_name}"

    def find_batch(self, display_name: str) -> str | None:
        return f"batches/fake-{display_name}" if (self.root / display_name).is_dir() else None

    def batch_state(self, remote: str) -> tuple[str, str | None, str | None]:
        d = self.root / remote.removeprefix("batches/fake-")
        polls = int((d / "polls").read_text()) + 1
        (d / "polls").write_text(str(polls))
        if polls <= self.polls_before_done:
            return "running", None, None
        if self.end_state != "succeeded":
            return self.end_state, None, f"fake batch {self.end_state}"
        out = d / "output.jsonl"
        if not out.exists():
            lines = []
            for line in (d / "input.jsonl").read_text().splitlines():
                row = json.loads(line)
                if row["key"] in self.drop:
                    continue
                if row["key"] in self.fail:
                    lines.append(json.dumps({"key": row["key"], "error": {"code": 400, "message": "fake failure"}}))
                    continue
                audio, usage = _fake_response(row["request"])
                lines.append(json.dumps({"key": row["key"], "response": {"candidates": [{"content": {"parts": [
                    {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(audio).decode()}}]},
                    "finishReason": "STOP"}], "usageMetadata": usage}}))  # fmt: skip
            out.write_text("\n".join(lines) + "\n")
        return "succeeded", str(out), None

    def download(self, file_name: str) -> bytes:
        return Path(file_name).read_bytes()

    def speak(self, model: str, request: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        return _fake_response(request)


def get(home: Path) -> TTSProvider:
    if OVERRIDE is not None:
        return OVERRIDE
    settings = load_settings(home)
    if (settings.get("ASSETFORGE_TTS_PROVIDER") or "").lower() == "fake":
        if not settings.fake_provider_enabled:
            raise ProviderError("The fake TTS provider needs ASSETFORGE_ENABLE_FAKE_PROVIDER=1", provider="fake", kind="config")
        return FakeTTS(Path(home) / "fake-tts")
    key = settings.gemini_api_key
    if not key:
        raise ProviderError("No Gemini API key", provider="gemini", kind="auth",
                            hint="Set GEMINI_API_KEY in $ASSETFORGE_HOME/.env")  # fmt: skip
    return GeminiTTS(key)
