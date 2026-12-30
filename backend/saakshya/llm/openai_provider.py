import json
import os
import time
import urllib.error
import urllib.request

from saakshya.llm.base import Capabilities, LLMError, parse_json_object
from saakshya.llm.bedrock_provider import clean_json_text

MAX_INPUT_TOKENS = 24_000
MAX_OUTPUT_TOKENS = 16_000  # gpt-5.x counts reasoning tokens inside max_completion_tokens
_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-5.4"


def _key() -> str | None:
    return os.environ.get("OPENAI_API_KEY") or None


class OpenAIProvider:
    """OpenAI Chat Completions (JSON mode). Not local: public documents only, like Gemini/Bedrock."""

    name = "openai"

    def __init__(self, settings=None):
        self.model = os.environ.get("SAAKSHYA_OPENAI_MODEL", DEFAULT_MODEL)
        self.reasoning_effort = os.environ.get("SAAKSHYA_OPENAI_REASONING", "low")
        self.capabilities = Capabilities(
            local=False, max_input_tokens=MAX_INPUT_TOKENS, json_schema=False
        )

    def __repr__(self) -> str:
        return f"OpenAIProvider(model={self.model!r}, reasoning_effort={self.reasoning_effort!r})"

    def generate_json(
        self, system: str, prompt: str, schema: dict, *, sensitive: bool = False
    ) -> dict:
        key = _key()
        if not key:
            raise LLMError("OPENAI_API_KEY is not set")
        system_text = (
            f"{system}\n\nRespond with a single JSON object and nothing else (no prose, no "
            "Markdown code fence). The JSON object must validate against this JSON Schema:\n"
            f"{json.dumps(schema, ensure_ascii=False)}"
        )
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_text},
                {"role": "user", "content": prompt},
            ],
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
            "response_format": {"type": "json_object"},
        }
        if self.reasoning_effort and self.reasoning_effort != "default":
            body["reasoning_effort"] = self.reasoning_effort
        data = json.dumps(body).encode()
        last = "unknown"
        for attempt in range(5):
            req = urllib.request.Request(
                _URL,
                data=data,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=300) as resp:
                    out = json.loads(resp.read())
                break
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}"
                if exc.code in (408, 409, 429) or exc.code >= 500:
                    time.sleep(min(2 ** attempt * 2, 30))
                    continue
                try:
                    msg = json.loads(exc.read()).get("error", {}).get("message", "")[:200]
                except Exception:  # noqa: BLE001
                    msg = ""
                raise LLMError(f"openai call failed: HTTP {exc.code} {msg}") from None
            except Exception as exc:  # noqa: BLE001
                last = type(exc).__name__
                time.sleep(min(2 ** attempt * 2, 30))
        else:
            raise LLMError(f"openai call failed after retries: {last}")
        try:
            choice = out["choices"][0]
            text = choice["message"].get("content")
            finish = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError):
            raise LLMError("openai returned an unexpected response shape") from None
        if finish == "length":
            raise LLMError("openai answer was cut off at the output token limit")
        return parse_json_object(clean_json_text(text))


def openai_status(settings=None) -> tuple[bool, str | None]:
    if not _key():
        return False, "OPENAI_API_KEY is not set"
    return True, None
