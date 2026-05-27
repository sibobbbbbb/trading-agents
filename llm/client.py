import asyncio
import dataclasses
import json
import logging
import re
import typing
from typing import TypeVar, Type

import litellm
from config import settings

logger = logging.getLogger(__name__)
T = TypeVar("T")

_MAX_TOKENS = 2048
_MAX_ATTEMPTS = 3
_REQUEST_TIMEOUT = 60  # detik — reasoning model bisa butuh 30–60s


def _find_json_objects(text: str) -> list[str]:
    results = []
    i = 0
    while i < len(text):
        if text[i] != '{':
            i += 1
            continue
        depth = 0
        in_string = False
        escape = False
        start = i
        while i < len(text):
            c = text[i]
            if escape:
                escape = False
            elif c == '\\':
                escape = True
            elif c == '"':
                in_string = not in_string
            elif not in_string:
                if c == '{':
                    depth += 1
                elif c == '}':
                    depth -= 1
                    if depth == 0:
                        results.append(text[start:i + 1])
                        i += 1
                        break
            i += 1
    return results


def _close_truncated(text: str) -> str:
    in_string = False
    escape = False
    depth = 0
    for c in text:
        if escape:
            escape = False
            continue
        if c == '\\' and in_string:
            escape = True
            continue
        if c == '"':
            in_string = not in_string
        elif not in_string:
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
    suffix = ''
    if in_string:
        suffix += '"'
    suffix += '}' * max(0, depth)
    return text + suffix


def _extract_json(text: str) -> dict:
    text = re.sub(r'<think>[\s\S]*?</think>', '', text, flags=re.IGNORECASE).strip()
    text = re.sub(r'<thinking>[\s\S]*?</thinking>', '', text, flags=re.IGNORECASE).strip()

    for block in reversed(re.findall(r'```(?:json)?\s*([\s\S]*?)```', text)):
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            pass

    for candidate in reversed(_find_json_objects(text)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    if '{' in text:
        repaired = _close_truncated(text[text.index('{'):])
        try:
            return json.loads(repaired)
        except json.JSONDecodeError:
            pass

    return json.loads(text)


def _schema_for(response_format: type) -> dict[str, str]:
    # ✅ Fix: pakai get_type_hints untuk resolve type hints modern
    hints = typing.get_type_hints(response_format)

    def _type_name(t) -> str:
        if hasattr(t, '__name__'):
            return t.__name__
        return str(t)

    return {
        f.name: _type_name(hints.get(f.name, f.type))
        for f in dataclasses.fields(response_format)
    }


async def complete(
    prompt: str,
    response_format: Type[T],
    role: str = "reasoning",        # ✅ tambahan: "reasoning" | "sentiment"
    model: str | None = None,
    api_key: str | None = None,
) -> T:
    fields = dataclasses.fields(response_format)
    schema = _schema_for(response_format)
    keys = list(schema.keys())

    # role-based model routing — falls back ke llm_model jika tidak di-set
    effective_model = model or (
        settings.reasoning_llm_model or settings.llm_model
        if role == "reasoning"
        else settings.sentiment_llm_model or settings.llm_model
    )

    system_msg = (
        "You are a precise JSON-only assistant. "
        "Respond with ONLY a single valid JSON object — "
        "no markdown, no explanation, no text outside the JSON braces."
    )
    user_msg = (
        f"{prompt}\n\n"
        f"Respond with ONLY a JSON object containing these keys: {keys}\n"
        f"Types: {json.dumps(schema)}\n"
        f"Rules: double quotes, strings ≤100 chars, no trailing commas, no comments."
    )

    last_exc: Exception = ValueError(f"no attempts made for {effective_model}")
    text = ""

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = await litellm.acompletion(
                model=effective_model,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
                api_key=api_key or settings.llm_api_key,
                max_tokens=_MAX_TOKENS,
                timeout=_REQUEST_TIMEOUT,   # ✅ Fix: timeout per request
            )
            msg = response.choices[0].message
            text = (msg.content or "").strip()

            if not text:
                text = (getattr(msg, "reasoning_content", None) or "").strip()

            if not text:
                logger.warning(
                    "[LLM] attempt %d/%d: empty content from %s — finish_reason=%s",
                    attempt, _MAX_ATTEMPTS, effective_model,
                    response.choices[0].finish_reason,
                )
                last_exc = ValueError(f"empty content from {effective_model}")
                # ✅ Fix: exponential backoff sebelum retry
                if attempt < _MAX_ATTEMPTS:
                    await asyncio.sleep(2 ** attempt)
                continue

            logger.debug("[LLM] attempt %d/%d raw (%d chars): %.400s",
                         attempt, _MAX_ATTEMPTS, len(text), text)

            data = _extract_json(text)

            kwargs: dict = {}
            for f in fields:
                if f.name in data:
                    kwargs[f.name] = data[f.name]
                elif f.default is not dataclasses.MISSING:
                    kwargs[f.name] = f.default
                elif f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
                    kwargs[f.name] = f.default_factory()            # type: ignore[misc]
                else:
                    raise KeyError(
                        f"required field '{f.name}' missing from LLM response"
                    )

            return response_format(**kwargs)

        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("[LLM] attempt %d/%d parse error: %s | text=%.400s",
                           attempt, _MAX_ATTEMPTS, e, text)
            last_exc = e
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(2 ** attempt)   # ✅ backoff untuk parse error juga

        except Exception as e:
            logger.warning("[LLM] attempt %d/%d API error: %s", attempt, _MAX_ATTEMPTS, e)
            last_exc = e
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(2 ** attempt)

    # ✅ Fix: raise dengan context lengkap
    raise RuntimeError(
        f"LLM {effective_model} failed after {_MAX_ATTEMPTS} attempts "
        f"for format={response_format.__name__}"
    ) from last_exc