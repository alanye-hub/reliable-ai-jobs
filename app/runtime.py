"""Objects shared by request handlers for the lifetime of the app."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.providers.fake_tts import FakeTTS
from app.providers.llm import build_grouping_model
from app.workers.slots import SynthesisSlots


@dataclass
class Runtime:
    settings: Settings
    slots: SynthesisSlots
    tts: Any
    grouping_model: Any

    @property
    def db(self) -> str:
        return self.settings.database_path

    @property
    def upstream_threads(self) -> int | None:
        return self.settings.upstream_threads if self.settings.capacity_isolation else None

    @classmethod
    def build(cls, settings: Settings) -> Runtime:
        return cls(
            settings=settings,
            slots=SynthesisSlots(
                settings.max_concurrent_synthesis, settings.synthesis_wait_seconds
            ),
            tts=FakeTTS(settings.tts_latency_seconds, settings.tts_failure_rate),
            grouping_model=build_grouping_model(settings),
        )
