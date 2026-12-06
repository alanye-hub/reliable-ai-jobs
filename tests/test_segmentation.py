from __future__ import annotations

import pytest

from app.providers.llm import FakeGroupingModel, OpenAICompatibleGroupingModel, _extract_json
from app.segmentation import segment
from app.segmentation.units import Limits, split_units
from app.segmentation.validate import InvalidGrouping, validate_groups

ENGLISH = (
    "The storm hit the coast at dawn. Fishermen pulled their boats onto the sand, "
    "shouting over the wind. By noon the harbor was empty.\n\n"
    "Three days later, the sea was calm again. Nobody talked about the storm, "
    "but everyone remembered the boat that never came back. Version 3.14 of the "
    "story says it was the captain's last trip."
)
CHINESE = (
    "乌台诗案后，苏轼被贬黄州。他在东坡开荒种地，日子清苦，却写下了《定风波》。"
    "“竹杖芒鞋轻胜马，谁怕？一蓑烟雨任平生。”\n\n"
    "多年以后，他又被贬到更远的惠州和儋州。每到一处，他都把苦日子过出了滋味。"
)
SAMPLES = [ENGLISH, CHINESE, ENGLISH * 6, "No punctuation at all " * 40, "短。"]


@pytest.mark.parametrize("behavior", sorted(FakeGroupingModel.BEHAVIORS))
@pytest.mark.parametrize("text", SAMPLES)
def test_output_always_reproduces_the_source(behavior, text):
    result = segment(text, FakeGroupingModel(behavior), max_chars=120)
    assert "".join(s.text for s in result.segments) == text
    assert all(s.chars <= 120 for s in result.segments)


@pytest.mark.parametrize("behavior", ["drop", "reorder", "overlong", "error", "garbage"])
def test_bad_model_output_falls_back_to_rules(behavior):
    result = segment(ENGLISH, FakeGroupingModel(behavior), max_chars=120)
    assert result.strategy == "fallback"
    assert {s.source for s in result.segments} == {"fallback"}
    assert result.warnings


def test_good_model_output_is_used():
    result = segment(ENGLISH, FakeGroupingModel("good"), max_chars=120)
    assert result.strategy == "model"
    assert result.warnings == []
    assert result.segments[-1].pause_ms == 0


def test_english_decimal_point_is_not_a_sentence_break():
    units = split_units("Pi is 3.14 exactly. Next.", max_unit_chars=80)
    assert [u.text for u in units] == ["Pi is 3.14 exactly. ", "Next."]


def test_chinese_closing_quote_stays_with_its_sentence():
    units = split_units("他说：“走吧。”然后离开了。", max_unit_chars=80)
    assert units[0].text == "他说：“走吧。”"


class TestValidator:
    units = split_units("One. Two. Three.", max_unit_chars=80)
    limits = Limits.for_maximum(100)

    def test_accepts_exact_cover(self):
        groups = validate_groups(self.units, [{"unit_ids": [1, 2]}, {"unit_ids": [3]}], self.limits)
        assert [g.unit_ids for g in groups] == [(1, 2), (3,)]

    @pytest.mark.parametrize(
        "proposal",
        [
            [{"unit_ids": [1, 2]}],  # missing 3
            [{"unit_ids": [1, 2]}, {"unit_ids": [2, 3]}],  # duplicate 2
            [{"unit_ids": [2, 1, 3]}],  # out of order
            [{"unit_ids": [1, 2, 3, 4]}],  # unknown id
            [{"unit_ids": []}, {"unit_ids": [1, 2, 3]}],  # empty group
            [{"unit_ids": ["a"]}],  # not an int
            "not a list",
            [],
        ],
    )
    def test_rejects_anything_else(self, proposal):
        with pytest.raises(InvalidGrouping):
            validate_groups(self.units, proposal, self.limits)


def test_json_extraction_handles_code_fences():
    assert _extract_json('```json\n{"segments": []}\n```') == {"segments": []}


def test_openai_client_parses_a_real_shaped_response(settings):
    import dataclasses

    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        content = '{"segments":[{"unit_ids":[1,2],"reason":"one beat"},{"unit_ids":[3]}]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    model = OpenAICompatibleGroupingModel(
        dataclasses.replace(settings, llm_api_key="test-key"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = segment("One. Two. Three.", model, max_chars=100)
    assert result.strategy == "model"
    assert [s.text for s in result.segments] == ["One. Two. ", "Three."]
