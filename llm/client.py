import dataclasses
import json
import re
from typing import TypeVar, Type

import litellm
from config import settings

T = TypeVar("T")


def _find_json_objects(text: str) -> list[str]:
    """Find all balanced {...} JSON objects in text, handling nested braces and strings."""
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
                        results.append(text[start:i+1])
                        i += 1
                        break
            i += 1
    return results


def _extract_json(text: str) -> dict:
    # Try markdown code blocks first
    blocks = re.findall(r'```(?:json)?\s*([\s\S]*?)```', text)
    for block in reversed(blocks):
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue
    # Find balanced JSON objects in the text
    candidates = _find_json_objects(text)
    for candidate in reversed(candidates):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    # Last resort
    return json.loads(text)


async def complete(prompt: str, response_format: Type[T], model: str | None = None, api_key: str | None = None) -> T:
    schema_fields = {f.name: str(f.type) for f in dataclasses.fields(response_format)}
    full_prompt = (
        f"{prompt}\n\n"
        f"Respond with ONLY a valid JSON object matching this schema: {json.dumps(schema_fields)}\n"
        f"Use double quotes for all strings. Keep string values under 50 characters. "
        f"Do not include any text before or after the JSON."
    )
    response = await litellm.acompletion(
        model=model or settings.llm_model,
        messages=[{"role": "user", "content": full_prompt}],
        api_key=api_key or settings.llm_api_key,
        max_tokens=512,
    )
    message = response.choices[0].message
    text = message.content or getattr(message, "reasoning_content", None) or ""
    text = text.strip()
    if not text:
        raise ValueError(f"LLM returned empty content for model {model or settings.llm_model}")
    data = _extract_json(text)
    return response_format(**{k: data[k] for k in schema_fields})
