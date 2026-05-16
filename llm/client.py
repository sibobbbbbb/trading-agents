import dataclasses
import json
from typing import TypeVar, Type

import litellm
from config import settings

T = TypeVar("T")


async def complete(prompt: str, response_format: Type[T]) -> T:
    """Call the configured LLM; parse JSON response into response_format dataclass."""
    schema_fields = {f.name: str(f.type) for f in dataclasses.fields(response_format)}
    full_prompt = (
        f"{prompt}\n\n"
        f"Respond with ONLY a JSON object matching this schema: {json.dumps(schema_fields)}"
    )
    response = await litellm.acompletion(
        model=settings.llm_model,
        messages=[{"role": "user", "content": full_prompt}],
        api_key=settings.llm_api_key,
    )
    text = response.choices[0].message.content.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text.strip())
    return response_format(**{k: data[k] for k in schema_fields})
