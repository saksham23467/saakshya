import json
import os
import re

from saakshya.llm.base import Capabilities, LLMError, parse_json_object

# Qwen3 on Bedrock: leave room in the context window for the answer.
MAX_INPUT_TOKENS = 24_000
MAX_OUTPUT_TOKENS = 8_192

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _credentials_present() -> bool:
    return bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))


def clean_json_text(text: str | None) -> str:
    """Drop reasoning blocks and a surrounding Markdown code fence, if any."""
    t = _THINK.sub("", text or "").strip()
    if t.startswith("```"):
        t = _FENCE.sub("", t).strip()
    return t


class BedrockProvider:
    """Amazon Bedrock (bedrock-runtime Converse API) inside the caller's own AWS account.

    Not local: it runs in AWS, so the residency guard lets only public documents through,
    exactly as for Gemini.
    """

    name = "bedrock"

    def __init__(self, settings):
        self.model = settings.bedrock_model
        self._region = settings.bedrock_region
        self.capabilities = Capabilities(
            local=False, max_input_tokens=MAX_INPUT_TOKENS, json_schema=False
        )

    def __repr__(self) -> str:
        return f"BedrockProvider(model={self.model!r}, region={self._region!r})"

    def generate_json(
        self, system: str, prompt: str, schema: dict, *, sensitive: bool = False
    ) -> dict:
        return self.generate_json_with_usage(system, prompt, schema)[0]

    def generate_json_with_usage(
        self,
        system: str,
        prompt: str,
        schema: dict,
        *,
        max_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> tuple[dict, int, int]:
        """Like ``generate_json`` but also returns (input_tokens, output_tokens) from Bedrock."""
        if not _credentials_present():
            raise LLMError("AWS credentials for Bedrock are not set")
        try:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=self._region,
                config=Config(
                    retries={"max_attempts": 5, "mode": "adaptive"},
                    read_timeout=300,
                    connect_timeout=10,
                ),
            )
            system_text = (
                f"{system}\n\nRespond with a single JSON object and nothing else (no prose, no "
                "Markdown code fence). The JSON object must validate against this JSON Schema:\n"
                f"{json.dumps(schema, ensure_ascii=False)}"
            )
            resp = client.converse(
                modelId=self.model,
                system=[{"text": system_text}],
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": min(max_tokens, MAX_OUTPUT_TOKENS), "temperature": 0},
            )
            blocks = resp["output"]["message"]["content"]
            text = "".join(b.get("text", "") for b in blocks)
            stop = resp.get("stopReason")
            usage = resp.get("usage") or {}
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
            detail = f"{type(exc).__name__}" + (f"/{code}" if code else "")
            raise LLMError(f"bedrock call failed: {detail}") from None
        if stop == "max_tokens":
            raise LLMError("bedrock answer was cut off at the output token limit")
        return (
            parse_json_object(clean_json_text(text)),
            int(usage.get("inputTokens") or 0),
            int(usage.get("outputTokens") or 0),
        )


def bedrock_status(settings) -> tuple[bool, str | None]:
    """Available when boto3 is installed and AWS credentials are in the environment."""
    try:
        import boto3  # noqa: F401
    except ImportError:
        return False, "boto3 is not installed"
    if not _credentials_present():
        return False, "AWS credentials for Bedrock are not set"
    if not settings.bedrock_model:
        return False, "SAAKSHYA_BEDROCK_MODEL is not set"
    return True, None
