"""Language model providers: Gemini free tier, or a scripted offline demo."""

import hashlib
import json
import re
from typing import Any, Protocol

from polarops.config import AppSettings

# Verified on the official pricing page as having a free tier (2026-12-24).
ALLOWED_MODELS = ("gemini-3.5-flash-lite",)
MAX_INPUT_CHARS = 40_000
MAX_OUTPUT_TOKENS = 4_000


class LLMError(RuntimeError):
    """No usable reply. The message is safe to show."""


class QuotaExceeded(LLMError):
    pass


class LLM(Protocol):
    name: str

    def generate(self, system: str, content: str, schema: dict[str, Any]) -> dict[str, Any]: ...


class Gemini:
    def __init__(self, settings: AppSettings) -> None:
        if not settings.live_calls_enabled:
            raise LLMError("live calls are off")
        key = settings.gemini_api_key.get_secret_value()
        if not key:
            raise LLMError("GEMINI_API_KEY is not set")
        if settings.gemini_model not in ALLOWED_MODELS:
            raise LLMError(f"model is not on the free allowlist: {', '.join(ALLOWED_MODELS)}")
        from google import genai
        from google.genai import types

        self._types = types
        self._client = genai.Client(api_key=key)
        self.name = settings.gemini_model
        self._limit = settings.gemini_max_requests
        self._cache: dict[str, dict[str, Any]] = {}
        self._exhausted = False
        self.usage = {"requests": 0, "cached": 0, "input_tokens": 0, "output_tokens": 0}

    def generate(self, system: str, content: str, schema: dict[str, Any]) -> dict[str, Any]:
        if len(system) + len(content) > MAX_INPUT_CHARS:
            raise LLMError("the request is over the input limit")
        key = hashlib.sha256(json.dumps([system, content, schema]).encode()).hexdigest()
        if key in self._cache:
            self.usage["cached"] += 1
            return self._cache[key]
        if self._exhausted or self.usage["requests"] >= self._limit:
            raise QuotaExceeded("the free request limit is used up; no further calls are made")
        self.usage["requests"] += 1
        types = self._types
        try:
            response = self._client.models.generate_content(
                model=self.name,
                contents=content,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=0,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                    http_options=types.HttpOptions(
                        timeout=30_000,
                        # Transient server errors only: a quota error is never retried.
                        retry_options=types.HttpRetryOptions(
                            attempts=3, http_status_codes=[500, 502, 503, 504]
                        ),
                    ),
                ),
            )
        except Exception as error:  # the SDK and its transport raise their own types
            code = getattr(error, "code", None)
            if code == 429:
                self._exhausted = True
                raise QuotaExceeded("Gemini free quota is exhausted") from None
            raise LLMError(f"Gemini call failed: {type(error).__name__} {code or ''}") from None
        used = response.usage_metadata
        if used:
            self.usage["input_tokens"] += used.prompt_token_count or 0
            self.usage["output_tokens"] += used.candidates_token_count or 0
        try:
            # flash-lite sometimes writes the degree sign as stray control characters.
            reply = json.loads(
                re.sub(
                    r"(?:\\u00[89][0-9a-f]|\\u0192|[\x80-\x9f\u0192])+(?=C\b)",
                    "\u00b0",
                    response.text or "",
                )
            )
        except json.JSONDecodeError:
            raise LLMError("Gemini returned no complete JSON") from None
        if not isinstance(reply, dict):
            raise LLMError("Gemini returned an unexpected shape")
        self._cache[key] = reply
        return reply


class Ollama:
    """Use an installed model on the local Ollama server."""

    def __init__(self, model: str) -> None:
        if "cloud" in model.lower():
            raise LLMError("choose a locally installed Ollama model")
        self.name = model

    def generate(self, system: str, content: str, schema: dict[str, Any]) -> dict[str, Any]:
        import httpx

        if len(system) + len(content) > MAX_INPUT_CHARS:
            raise LLMError("the request is over the input limit")
        payload = {
            "model": self.name,
            "system": system,
            "prompt": content,
            "format": schema,
            "stream": False,
            "options": {"temperature": 0, "num_predict": MAX_OUTPUT_TOKENS},
        }
        try:
            with httpx.Client(trust_env=False, timeout=90) as client:
                response = client.post("http://127.0.0.1:11434/api/generate", json=payload)
                response.raise_for_status()
                reply = json.loads(response.json()["response"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
            raise LLMError(f"Local Ollama request failed: {type(error).__name__}") from None
        if not isinstance(reply, dict):
            raise LLMError("Ollama returned an unexpected shape")
        return reply


class OfflineDemo:
    """Keyword routing and a fixed summary, so the app runs without a key. Not a model."""

    name = "offline demo (not Gemini)"

    def generate(self, system: str, content: str, schema: dict[str, Any]) -> dict[str, Any]:
        data = json.loads(content)
        if "tool_calls" in schema["properties"]:
            return self._plan(data)
        ids = [item["id"] for item in data["evidence"]]
        return {
            "summary": "Offline demo: no language model was used. The collected evidence is below."
            + "".join(f" [{i}]" for i in ids[:6]),
            "answered": bool(ids),
            "recommendations": [],
            "missing": ["A written assessment needs a configured language model."],
        }

    def _plan(self, data: dict[str, Any]) -> dict[str, Any]:
        question = data["question"]
        lower = question.lower()
        if data["results_so_far"]:
            return {"intent": "other", "tool_calls": [], "clarification": ""}
        found = re.search(r"SHP-\d+", question, re.I)
        calls: list[dict[str, str]] = []
        ambiguous = re.search(r"कल वाली गाड़ी|कल की गाड़ी|\bkal (?:wali|ki) (?:gaadi|gadi)\b", lower)
        if ambiguous and not found:
            prior = json.dumps(data.get("earlier_turns", []))
            candidates = list(dict.fromkeys(re.findall(r"SHP-\d+", prior, re.I)))
            options = " (" + ", ".join(candidates) + ")" if candidates else ""
            return {
                "intent": "shipment", "tool_calls": [],
                "clarification": f"किस shipment की बात कर रहे हैं{options}?",
            }
        if found:
            shipment = found.group(0).upper()
            calls.append({"tool": "shipment", "shipment_id": shipment})
            calls.append({"tool": "search_policy", "query": _policy_query(question)})
            if "weather" in lower:
                calls.append({"tool": "weather", "shipment_id": shipment})
        elif "incident" in lower:
            calls.append({"tool": "open_incidents"})
        elif "fleet" in lower or "active" in lower:
            calls.append({"tool": "active_fleet"})
        elif re.search(r"\b(my|this|the) (shipment|load|truck)\b", lower):
            return {"intent": "shipment", "tool_calls": [], "clarification": "Which shipment id?"}
        else:
            calls.append({"tool": "search_policy", "query": _policy_query(question)})
        return {
            "intent": "shipment" if found else "policy",
            "tool_calls": calls,
            "clarification": "",
        }


def _policy_query(question: str) -> str:
    """A shipment id and a compound question both lower the similarity to any policy."""
    if re.search(r"temperature|limit|warm|cold", question, re.I):
        return "What temperature must the goods be kept at during transit?"
    return re.sub(r"SHP-\d+", "the shipment", question, flags=re.I)


def provider(settings: AppSettings) -> LLM:
    """Gemini when live calls are on and a key is set; otherwise the labelled offline demo."""
    if settings.ollama_model:
        return Ollama(settings.ollama_model)
    if settings.live_calls_enabled and settings.gemini_api_key.get_secret_value():
        return Gemini(settings)
    return OfflineDemo()
