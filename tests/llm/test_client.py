import dataclasses
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from llm.client import complete


@dataclasses.dataclass
class _Out:
    action: str
    confidence: float


def _fake_response(content: str):
    msg = SimpleNamespace(content=content, reasoning_content=None)
    choice = SimpleNamespace(message=msg, finish_reason="stop")
    return SimpleNamespace(choices=[choice])


@pytest.mark.asyncio
async def test_reasoning_is_deterministic_temperature_zero():
    # The reasoning path must request deterministic decoding (temperature=0, top_p=1)
    with patch("llm.client.litellm.acompletion", new_callable=AsyncMock) as mock:
        mock.return_value = _fake_response('{"action": "HOLD", "confidence": 0.3}')
        await complete("prompt", _Out, role="reasoning")
    kwargs = mock.call_args.kwargs
    assert kwargs["temperature"] == 0.0
    assert kwargs["top_p"] == 1.0


@pytest.mark.asyncio
async def test_audit_bundle_captures_prompt_and_raw_response():
    audit: dict = {}
    raw = '{"action": "LONG", "confidence": 0.8}'
    with patch("llm.client.litellm.acompletion", new_callable=AsyncMock) as mock:
        mock.return_value = _fake_response(raw)
        await complete("the-user-prompt", _Out, role="reasoning", audit=audit)
    assert audit["raw_response"] == raw
    assert "the-user-prompt" in audit["user_prompt"]
    assert audit["model"]  # model name recorded for replay
