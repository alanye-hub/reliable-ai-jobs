"""A stand-in for a slow, sometimes-failing, billable TTS vendor.

It blocks the calling thread (like most vendor SDKs) for `latency` seconds.
Include the marker "[tts-fail]" in the text to force a failure on demand.
"""

from __future__ import annotations

import hashlib
import random
import time
from typing import Any

FAIL_MARKER = "[tts-fail]"


class TTSError(RuntimeError):
    pass


class FakeTTS:
    def __init__(self, latency: float = 1.0, failure_rate: float = 0.0, seed: int | None = None):
        self.latency = max(0.0, latency)
        self.failure_rate = min(1.0, max(0.0, failure_rate))
        self._random = random.Random(seed)

    def synthesize(self, segments: list[str]) -> dict[str, Any]:
        time.sleep(self.latency)
        text = "".join(segments)
        if FAIL_MARKER in text or self._random.random() < self.failure_rate:
            raise TTSError("TTS provider failed")
        return {
            "audio_id": hashlib.sha256(text.encode()).hexdigest()[:16],
            "segments": len(segments),
        }
