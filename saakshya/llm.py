"""Pluggable readers.

(a) Azure OpenAI, labelled Copilot-compatible, because that is what Microsoft
    Copilot runs on inside the bank. This process only reads environment
    variables. It does not create any Azure resource.
(b) An OpenAI-compatible local endpoint (Ollama or any server on localhost).
(c) A deterministic offline reader so the demo runs with no keys and no network.

The offline reader is not a language model. Gates still check its quotes.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx


class MissingLLMConfig(RuntimeError):
    pass


class LLMAdapter:
    kind = "base"
    label = "unset"

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        raise NotImplementedError


class MockAdapter(LLMAdapter):
    kind = "mock"
    label = "Offline / mock (no API)"

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        return {
            "mode": "mock",
            "label": self.label,
            "note": "Deterministic second reader. No model was called and no text was sent off the machine.",
        }


class AzureOpenAIAdapter(LLMAdapter):
    kind = "azure"
    label = "Copilot-compatible (Azure OpenAI)"

    def __init__(self) -> None:
        self.endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").strip().rstrip("/")
        self.key = os.environ.get("AZURE_OPENAI_API_KEY", "").strip()
        self.deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "").strip()
        self.version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21").strip()
        if not (self.endpoint and self.key and self.deployment):
            raise MissingLLMConfig(
                "Azure OpenAI is not configured. Set AZURE_OPENAI_ENDPOINT, "
                "AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT. "
                "Saakshya does not create cloud resources. Use SAAKSHYA_LLM=mock to run offline."
            )

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        url = (
            f"{self.endpoint}/openai/deployments/{self.deployment}/chat/completions"
            f"?api-version={self.version}"
        )
        response = httpx.post(
            url,
            headers={"api-key": self.key, "content-type": "application/json"},
            json={
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0,
                "response_format": {"type": "json_object"},
            },
            timeout=120,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return json.loads(content)


class LocalOpenAIAdapter(LLMAdapter):
    kind = "local"
    label = "Local OpenAI-compatible endpoint"

    def __init__(self) -> None:
        self.base = os.environ.get("LOCAL_LLM_BASE_URL", "http://127.0.0.1:11434/v1").strip().rstrip("/")
        self.model = os.environ.get("LOCAL_LLM_MODEL", "llama3.1").strip()
        self.key = os.environ.get("LOCAL_LLM_API_KEY", "").strip()

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        headers = {"content-type": "application/json"}
        if self.key:
            headers["authorization"] = f"Bearer {self.key}"
        response = httpx.post(
            f"{self.base}/chat/completions",
            headers=headers,
            json={
                "model": self.model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=180,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end < start:
            raise ValueError("Local model did not return JSON.")
        return json.loads(content[start : end + 1])


def get_adapter(mode: str | None = None) -> LLMAdapter:
    selected = (mode or os.environ.get("SAAKSHYA_LLM") or "mock").strip().lower()
    if selected in {"mock", "offline", "none"}:
        return MockAdapter()
    if selected in {"azure", "copilot"}:
        return AzureOpenAIAdapter()
    if selected in {"local", "ollama"}:
        return LocalOpenAIAdapter()
    raise MissingLLMConfig(f"Unknown SAAKSHYA_LLM={selected!r}. Use mock, azure or local.")
