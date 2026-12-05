"""Google AI Studio v1beta REST client with 4-key rotation, thoughtSignature preservation, and retry guards."""

from __future__ import annotations

import json
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import requests

from northwind_eval.config import AppSettings, recommended_call_interval


class QuotaExhaustedError(RuntimeError):
    """Raised when all available API key slots exhaust daily quota."""


class BudgetExceededError(RuntimeError):
    """Raised when the run reaches the configured max_calls ceiling."""


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMUsage:
    prompt_tokens: int = 0
    candidates_tokens: int = 0
    thoughts_tokens: int = 0
    total_tokens: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "candidates_tokens": self.candidates_tokens,
            "thoughts_tokens": self.thoughts_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)
    raw_model_parts: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    interaction_id: str | None = None
    key_slot: int | None = None


@dataclass
class DecisionResponse:
    answers: dict[str, Any] = field(default_factory=dict)
    usage: LLMUsage = field(default_factory=LLMUsage)
    model: str = ""
    latency_s: float = 0.0


class LLMClient(Protocol):
    calls_made: int

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse: ...


_UNSUPPORTED_SCHEMA_KEYS = {"default", "additionalProperties", "$schema", "title"}


def sanitize_schema(schema: Any) -> Any:
    """Recursively strip JSON Schema keys rejected by Gemini v1beta functionDeclarations."""
    if isinstance(schema, list):
        return [sanitize_schema(item) for item in schema]
    if isinstance(schema, dict):
        cleaned: dict[str, Any] = {}
        for k, v in schema.items():
            if k in _UNSUPPORTED_SCHEMA_KEYS:
                continue
            cleaned[k] = sanitize_schema(v)
        return cleaned
    return schema


def _is_daily_quota_error(status_code: int, body_text: str) -> bool:
    msg = (body_text or "").lower()
    if status_code not in (429, 403) and "quota" not in msg:
        return False
    if "limit: 0" in msg:
        return True
    if any(m in msg for m in ("perminute", "per_minute", "tokensperminute", "requestsperminute")):
        return False
    daily_markers = ("perday", "per_day", "per day", "requests per day", "requestsperday", "generate_requests_per_day")
    return any(m in msg for m in daily_markers)


def _channel_for_model(model: str) -> str:
    low = (model or "").lower()
    if low.startswith("antigravity:"):
        return "antigravity"
    if "4-hydrogen" in low:
        return "direct_hydrogen"
    if "decision" in low:
        return "decision"
    return "default"


def _extract_retry_delay_sec(body_text: str, headers: Any) -> float | None:
    retry_after = headers.get("Retry-After") if headers else None
    if retry_after:
        try:
            return float(retry_after)
        except ValueError:
            pass
    m = re.search(r"retry in\s+(\d+(?:\.\d+)?)\s*s", body_text or "", re.IGNORECASE)
    if m:
        return float(m.group(1))
    m2 = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body_text or "", re.IGNORECASE)
    if m2:
        return float(m2.group(1))
    return None


def _is_transient_busy_error(status_code: int, body_text: str) -> bool:
    if status_code in (500, 502, 503, 504):
        return True
    if status_code == 429 and not _is_daily_quota_error(status_code, body_text):
        return True
    msg = (body_text or "").lower()
    return any(k in msg for k in ("overloaded", "unavailable", "high demand", "try again", "rate limit"))


class GeminiClient:
    """Google AI Studio v1beta REST + Antigravity Interactions + Decisions client with 4-key rotation."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
    INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

    def __init__(
        self,
        api_keys: list[str] | str,
        *,
        min_call_interval_sec: float | None = None,
        max_calls: int | None = None,
        max_retries: int = 10,
        timeout_sec: float = 240.0,
        session: requests.Session | None = None,
        strong_agent: str = "antigravity-preview-latest",
        use_antigravity_for_strong: bool = True,
    ) -> None:
        keys = [api_keys] if isinstance(api_keys, str) else list(api_keys)
        keys = [k.strip() for k in keys if k and "your_google_ai_studio_key" not in k]
        if not keys:
            raise ValueError("Missing valid GEMINI_API_KEY in configuration.")
        self._keys = keys
        self._exhausted_slots_by_channel: dict[str, set[int]] = {}
        self._cursor = 0
        self._last_call_by_slot: dict[int, float] = {}
        self._antigravity_env_by_slot: dict[int, str] = {}
        self._min_interval_override = min_call_interval_sec
        self._max_calls = max_calls
        self._max_retries = max_retries
        self._timeout_sec = timeout_sec
        self._custom_session = session is not None
        self._session = session
        self._thread_local = threading.local()
        self._strong_agent = strong_agent
        self._use_antigravity_for_strong = use_antigravity_for_strong
        self._lock = threading.Lock()
        self.calls_made = 0

    @classmethod
    def from_settings(
        cls,
        settings: AppSettings | None = None,
        *,
        key_slot: int | None = None,
        max_calls: int | None = None,
        use_antigravity_for_strong: bool | None = None,
    ) -> "GeminiClient":
        cfg = settings or AppSettings()
        if key_slot is not None:
            keys = [cfg.get_api_key(key_slot)]
        else:
            keys = [k for _, k in cfg.available_api_keys()]
        use_agy = cfg.use_antigravity_for_strong if use_antigravity_for_strong is None else use_antigravity_for_strong
        return cls(
            keys,
            max_calls=max_calls,
            strong_agent=cfg.gemini_strong_agent,
            use_antigravity_for_strong=use_agy,
        )

    def _mark_slot_exhausted(self, slot: int, model: str) -> int:
        channel = _channel_for_model(model)
        with self._lock:
            s = self._exhausted_slots_by_channel.setdefault(channel, set())
            s.add(slot)
            return len(self._keys) - len(s)

    def _get_session(self) -> requests.Session:
        if self._custom_session and self._session is not None:
            return self._session
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._thread_local.session = sess
        return sess

    def _reset_session(self) -> None:
        if self._custom_session:
            return
        old = getattr(self._thread_local, "session", None)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        self._thread_local.session = requests.Session()

    def _acquire_key_and_pace(self, model: str) -> tuple[int, str]:
        channel = _channel_for_model(model)
        interval = (
            float(self._min_interval_override)
            if self._min_interval_override is not None
            else recommended_call_interval(model)
        )
        wait_s = 0.0
        with self._lock:
            if self._max_calls is not None and self.calls_made >= self._max_calls:
                raise BudgetExceededError(f"Reached --max-calls limit ({self._max_calls}).")

            exhausted = self._exhausted_slots_by_channel.get(channel, set())
            available = [i for i in range(len(self._keys)) if i not in exhausted]
            if not available:
                raise QuotaExhaustedError(f"All {len(self._keys)} API key slots exhausted daily quota ({channel}).")

            slot = available[self._cursor % len(available)]
            self._cursor = (self._cursor + 1) % len(self._keys)

            now = time.monotonic()
            last_ts = self._last_call_by_slot.get(slot, 0.0)
            if interval > 0 and last_ts > now - interval:
                wait_s = max(0.0, (last_ts + interval) - now)
            self._last_call_by_slot[slot] = now + wait_s
            self.calls_made += 1
            api_key = self._keys[slot]
        if wait_s > 0:
            time.sleep(wait_s)
        return slot, api_key

    def _acquire_pinned_slot_and_pace(self, slot: int, model: str) -> tuple[int, str]:
        channel = _channel_for_model(model)
        interval = (
            float(self._min_interval_override)
            if self._min_interval_override is not None
            else recommended_call_interval(model)
        )
        wait_s = 0.0
        with self._lock:
            if self._max_calls is not None and self.calls_made >= self._max_calls:
                raise BudgetExceededError(f"Reached --max-calls limit ({self._max_calls}).")
            if slot < 0 or slot >= len(self._keys):
                raise RuntimeError(f"Invalid pinned key slot {slot}.")
            exhausted = self._exhausted_slots_by_channel.get(channel, set())
            if slot in exhausted:
                raise QuotaExhaustedError(f"Pinned API key slot {slot + 1} exhausted daily quota for {model} ({channel}).")

            now = time.monotonic()
            last_ts = self._last_call_by_slot.get(slot, 0.0)
            if interval > 0 and last_ts > now - interval:
                wait_s = max(0.0, (last_ts + interval) - now)
            self._last_call_by_slot[slot] = now + wait_s
            self.calls_made += 1
            api_key = self._keys[slot]
        if wait_s > 0:
            time.sleep(wait_s)
        return slot, api_key

    @staticmethod
    def build_rest_payload(
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Serialize conversation into v1beta REST JSON, grouping tool responses and keeping raw_parts."""
        contents: list[dict[str, Any]] = []
        pending_tool_parts: list[dict[str, Any]] = []

        def _flush_tool_parts() -> None:
            if pending_tool_parts:
                contents.append({"role": "user", "parts": list(pending_tool_parts)})
                pending_tool_parts.clear()

        for msg in messages:
            role = msg.get("role", "user")
            if role == "tool":
                tool_name = msg.get("tool_name", "tool")
                raw_content = msg.get("content", "")
                try:
                    parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
                    payload = parsed if isinstance(parsed, dict) else {"result": parsed}
                except Exception:
                    payload = {"result": str(raw_content)}
                pending_tool_parts.append(
                    {
                        "functionResponse": {
                            "name": tool_name,
                            "response": payload,
                        }
                    }
                )
                continue

            _flush_tool_parts()
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": str(msg.get("content", ""))}]})
            elif role == "assistant":
                raw_parts = msg.get("raw_parts")
                if raw_parts:
                    contents.append({"role": "model", "parts": raw_parts})
                else:
                    parts: list[dict[str, Any]] = []
                    if msg.get("content"):
                        parts.append({"text": str(msg["content"])})
                    for tc in msg.get("tool_calls", []):
                        parts.append(
                            {
                                "functionCall": {
                                    "name": tc["name"],
                                    "args": tc.get("arguments", {}),
                                }
                            }
                        )
                    if parts:
                        contents.append({"role": "model", "parts": parts})

        _flush_tool_parts()

        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if tool_schemas:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": s["name"],
                            "description": s.get("description", ""),
                            "parameters": sanitize_schema(
                                s.get("parameters", {"type": "object", "properties": {}})
                            ),
                        }
                        for s in tool_schemas
                    ]
                }
            ]
        return body

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse:
        clean_model = model.removeprefix("models/")
        if self._use_antigravity_for_strong and "4-hydrogen" in clean_model.lower():
            return self._generate_via_antigravity(
                model=clean_model,
                system_prompt=system_prompt,
                messages=messages,
                tool_schemas=tool_schemas,
            )

        url = f"{self.BASE_URL}/{clean_model}:generateContent"
        payload = self.build_rest_payload(
            system_prompt=system_prompt,
            messages=messages,
            tool_schemas=tool_schemas,
            temperature=temperature,
        )

        last_err = ""
        for attempt in range(self._max_retries + 1):
            slot, api_key = self._acquire_key_and_pace(clean_model)
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            }
            t0 = time.perf_counter()
            try:
                resp = self._get_session().post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=(20.0, self._timeout_sec),
                )
            except requests.RequestException as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                self._reset_session()
                if attempt < self._max_retries:
                    is_handshake = isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError, requests.ConnectionError))
                    delay = min(12.0, 1.0 * (attempt + 1)) if is_handshake else min(30.0, 2.5 * (2**attempt)) + random.uniform(0.5, 1.5)
                    print(f"[RETRY {attempt + 1}/{self._max_retries}] Network/SSL error ({type(exc).__name__}), sleeping {delay:.1f}s...")
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Gemini network request failed after retries: {last_err}") from exc

            latency_s = round(time.perf_counter() - t0, 3)
            if resp.status_code == 200:
                parsed = self._parse_rest_response(resp.json())
                parsed.model = clean_model
                parsed.latency_s = latency_s
                parsed.key_slot = slot
                return parsed

            body_text = resp.text
            last_err = f"HTTP {resp.status_code}: {body_text[:900]}"
            if _is_daily_quota_error(resp.status_code, body_text):
                remaining = self._mark_slot_exhausted(slot, clean_model)
                if remaining > 0:
                    print(f"[KEY FAILOVER] Key slot {slot + 1} hit daily quota on {clean_model}; switching key ({remaining} remaining).")
                    continue
                raise QuotaExhaustedError(f"All Gemini API key slots exhausted daily quota ({clean_model}): {body_text[:900]}")

            if _is_transient_busy_error(resp.status_code, body_text) and attempt < self._max_retries:
                parsed_delay = _extract_retry_delay_sec(body_text, resp.headers)
                if parsed_delay is not None:
                    delay = min(75.0, max(2.0, parsed_delay)) + random.uniform(0.8, 2.0)
                else:
                    delay = min(60.0, 5.0 * (2**attempt)) + random.uniform(0.5, 2.0)
                print(f"[RETRY {attempt + 1}/{self._max_retries}] HTTP {resp.status_code} busy/TPM/RPM on {clean_model} (slot {slot + 1}), sleeping {delay:.1f}s...")
                time.sleep(delay)
                continue

            raise RuntimeError(f"Gemini REST error ({clean_model}): {last_err}")

        raise RuntimeError(f"Gemini call failed after {self._max_retries} retries: {last_err}")

    @staticmethod
    def _build_antigravity_input(
        system_prompt: str,
        messages: list[dict[str, Any]],
        has_tools: bool,
    ) -> tuple[Any, str | None, int | None]:
        """Build Interactions API input payload + optional continuation pinning."""
        last_asst_idx = -1
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "assistant":
                last_asst_idx = i
                break

        if last_asst_idx >= 0 and messages[last_asst_idx].get("interaction_id"):
            trailing = messages[last_asst_idx + 1 :]
            if trailing and all(m.get("role") == "tool" for m in trailing):
                results_payload = [
                    {
                        "type": "function_result",
                        "call_id": str(m.get("tool_call_id") or ""),
                        "name": str(m.get("tool_name") or "tool"),
                        "result": str(m.get("content") or ""),
                    }
                    for m in trailing
                ]
                return (
                    results_payload,
                    str(messages[last_asst_idx]["interaction_id"]),
                    messages[last_asst_idx].get("key_slot"),
                )

        tool_guard = (
            "CRITICAL: Do NOT invoke any built-in shell, terminal, browser, or filesystem sandbox tools. "
            "Use ONLY the declared custom function tools provided in the request."
            if has_tools
            else "CRITICAL: Do NOT invoke any built-in shell, terminal, browser, or filesystem sandbox tools. "
            "Answer directly from the provided prompt context only."
        )
        parts: list[str] = []
        if system_prompt.strip():
            parts.append(f"<system_instructions>\n{system_prompt.strip()}\n{tool_guard}\n</system_instructions>")
        else:
            parts.append(f"<system_instructions>\n{tool_guard}\n</system_instructions>")

        if len(messages) == 1 and messages[0].get("role") == "user":
            parts.append(str(messages[0].get("content", "")))
        else:
            for msg in messages:
                role = msg.get("role", "user").upper()
                parts.append(f"[{role}]\n{msg.get('content', '')}")
        return "\n\n".join(parts), None, None

    @staticmethod
    def _parse_antigravity_response(data: dict[str, Any]) -> LLMResponse:
        text_chunks: list[str] = []
        tool_calls: list[ToolCallRequest] = []

        for step in data.get("steps") or []:
            stype = step.get("type")
            if stype == "model_output":
                for item in step.get("content") or []:
                    if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                        text_chunks.append(str(item["text"]))
                    elif isinstance(item, str) and item:
                        text_chunks.append(item)
            elif stype == "function_call":
                tc_name = step.get("name")
                if tc_name:
                    tool_calls.append(
                        ToolCallRequest(
                            id=str(step.get("id") or f"call_{uuid.uuid4().hex[:10]}"),
                            name=str(tc_name),
                            arguments=dict(step.get("arguments") or {}),
                        )
                    )

        if not text_chunks and isinstance(data.get("outputs"), list):
            for out_item in data["outputs"]:
                if isinstance(out_item, dict):
                    if out_item.get("type") == "text" and out_item.get("text"):
                        text_chunks.append(str(out_item["text"]))
                    for citem in out_item.get("content") or []:
                        if isinstance(citem, dict) and citem.get("type") == "text" and citem.get("text"):
                            text_chunks.append(str(citem["text"]))

        um = data.get("usage") or {}
        in_tok = int(um.get("total_input_tokens", 0) or 0)
        out_tok = int(um.get("total_output_tokens", 0) or 0)
        th_tok = int(um.get("total_thought_tokens", 0) or 0)
        tot_tok = int(um.get("total_tokens", in_tok + out_tok + th_tok) or 0)

        return LLMResponse(
            text="\n".join(text_chunks).strip(),
            tool_calls=tool_calls,
            usage=LLMUsage(
                prompt_tokens=in_tok,
                candidates_tokens=out_tok,
                thoughts_tokens=th_tok,
                total_tokens=tot_tok,
            ),
            interaction_id=data.get("id"),
        )

    def _generate_via_antigravity(
        self,
        *,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        clean_model = model.removeprefix("models/")
        input_payload, prev_interaction_id, pinned_slot = self._build_antigravity_input(
            system_prompt,
            messages,
            has_tools=bool(tool_schemas),
        )
        pace_model = f"antigravity:{clean_model}"
        last_err = ""

        for attempt in range(self._max_retries + 1):
            if prev_interaction_id and pinned_slot is not None:
                slot, api_key = self._acquire_pinned_slot_and_pace(int(pinned_slot), pace_model)
            else:
                slot, api_key = self._acquire_key_and_pace(pace_model)

            with self._lock:
                cached_env = self._antigravity_env_by_slot.get(slot)
            env_param: Any = cached_env if cached_env else {"type": "remote"}

            payload: dict[str, Any] = {
                "agent": self._strong_agent,
                "input": input_payload,
                "environment": env_param,
                "agent_config": {"type": "antigravity", "model": clean_model},
                "store": True,
            }
            if prev_interaction_id:
                payload["previous_interaction_id"] = prev_interaction_id
            if tool_schemas:
                payload["tools"] = [
                    {
                        "type": "function",
                        "name": s["name"],
                        "description": s.get("description", ""),
                        "parameters": sanitize_schema(
                            s.get("parameters", {"type": "object", "properties": {}})
                        ),
                    }
                    for s in tool_schemas
                ]

            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            }
            t0 = time.perf_counter()
            try:
                resp = self._get_session().post(
                    self.INTERACTIONS_URL,
                    headers=headers,
                    json=payload,
                    timeout=(20.0, self._timeout_sec),
                )
            except requests.RequestException as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                self._reset_session()
                if attempt < self._max_retries:
                    is_handshake = isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError, requests.ConnectionError))
                    delay = min(12.0, 1.0 * (attempt + 1)) if is_handshake else min(30.0, 2.5 * (2**attempt)) + random.uniform(0.5, 1.5)
                    print(f"[RETRY {attempt + 1}/{self._max_retries}] Network/SSL error on Antigravity ({type(exc).__name__}), sleeping {delay:.1f}s...")
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Antigravity network request failed after retries: {last_err}") from exc

            if resp.status_code == 200:
                data = resp.json()
                env_id = data.get("environment_id")
                if env_id:
                    with self._lock:
                        self._antigravity_env_by_slot[slot] = str(env_id)

                # Poll if interaction stays in_progress
                poll_start = time.monotonic()
                while data.get("status") == "in_progress" and data.get("id"):
                    if time.monotonic() - poll_start > 120.0:
                        raise RuntimeError(f"Antigravity interaction {data.get('id')} timed out in_progress.")
                    time.sleep(2.0)
                    poll_resp = self._get_session().get(
                        f"{self.INTERACTIONS_URL}/{data['id']}",
                        headers=headers,
                        timeout=(20.0, self._timeout_sec),
                    )
                    if poll_resp.status_code == 200:
                        data = poll_resp.json()
                    elif _is_transient_busy_error(poll_resp.status_code, poll_resp.text):
                        continue
                    else:
                        raise RuntimeError(f"Antigravity poll error HTTP {poll_resp.status_code}: {poll_resp.text[:500]}")

                latency_s = round(time.perf_counter() - t0, 3)
                parsed = self._parse_antigravity_response(data)
                parsed.model = clean_model
                parsed.latency_s = latency_s
                parsed.key_slot = slot
                return parsed

            body_text = resp.text
            last_err = f"HTTP {resp.status_code}: {body_text[:900]}"

            # Evict expired/stale environment_id and immediately retry with {"type": "remote"}
            if resp.status_code in (400, 404) and cached_env and "environment" in body_text.lower() and attempt < self._max_retries:
                with self._lock:
                    self._antigravity_env_by_slot.pop(slot, None)
                print(f"[ENV RESET] Evicted stale Antigravity environment on slot {slot + 1}; retrying fresh remote env.")
                continue

            if _is_daily_quota_error(resp.status_code, body_text):
                remaining = self._mark_slot_exhausted(slot, pace_model)
                if not prev_interaction_id and remaining > 0:
                    print(f"[KEY FAILOVER] Key slot {slot + 1} hit daily quota on Antigravity {clean_model}; switching key ({remaining} remaining).")
                    continue
                raise QuotaExhaustedError(f"All Gemini API key slots exhausted daily quota (Antigravity {clean_model}): {body_text[:900]}")

            if _is_transient_busy_error(resp.status_code, body_text) and attempt < self._max_retries:
                parsed_delay = _extract_retry_delay_sec(body_text, resp.headers)
                delay = (
                    min(75.0, max(2.0, parsed_delay)) + random.uniform(0.8, 2.0)
                    if parsed_delay is not None
                    else min(60.0, 5.0 * (2**attempt)) + random.uniform(0.5, 2.0)
                )
                print(f"[RETRY {attempt + 1}/{self._max_retries}] HTTP {resp.status_code} busy/TPM/RPM on Antigravity {clean_model} (slot {slot + 1}), sleeping {delay:.1f}s...")
                time.sleep(delay)
                continue

            raise RuntimeError(f"Antigravity REST error ({clean_model}): {last_err}")

        raise RuntimeError(f"Antigravity call failed after {self._max_retries} retries: {last_err}")

    def decide(
        self,
        *,
        model: str = "gemini-decision-1",
        input_text: str,
        questions: dict[str, Any],
    ) -> DecisionResponse:
        """Call Google AI Studio v1beta/decisions endpoint with zero output tokens."""
        clean_model = model.removeprefix("models/")
        payload = {
            "model": clean_model,
            "input": input_text,
            "questions": questions,
        }
        last_err = ""
        for attempt in range(self._max_retries + 1):
            slot, api_key = self._acquire_key_and_pace(clean_model)
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            }
            t0 = time.perf_counter()
            try:
                resp = self._get_session().post(
                    self.DECISIONS_URL,
                    headers=headers,
                    json=payload,
                    timeout=(20.0, self._timeout_sec),
                )
            except requests.RequestException as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                self._reset_session()
                if attempt < self._max_retries:
                    is_handshake = isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError, requests.ConnectionError))
                    delay = min(12.0, 1.0 * (attempt + 1)) if is_handshake else min(30.0, 2.5 * (2**attempt)) + random.uniform(0.5, 1.5)
                    print(f"[RETRY {attempt + 1}/{self._max_retries}] Network/SSL error on decisions ({type(exc).__name__}), sleeping {delay:.1f}s...")
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Gemini Decisions network request failed after retries: {last_err}") from exc

            latency_s = round(time.perf_counter() - t0, 3)
            if resp.status_code == 200:
                data = resp.json()
                um = data.get("usage") or {}
                in_tok = int(um.get("total_input_tokens", um.get("total_tokens", 0)) or 0)
                out_tok = int(um.get("total_output_tokens", 0) or 0)
                tot_tok = int(um.get("total_tokens", in_tok + out_tok) or 0)
                return DecisionResponse(
                    answers=dict(data.get("answers") or {}),
                    usage=LLMUsage(
                        prompt_tokens=in_tok,
                        candidates_tokens=out_tok,
                        thoughts_tokens=0,
                        total_tokens=tot_tok,
                    ),
                    model=clean_model,
                    latency_s=latency_s,
                )

            body_text = resp.text
            last_err = f"HTTP {resp.status_code}: {body_text[:900]}"
            if _is_daily_quota_error(resp.status_code, body_text):
                remaining = self._mark_slot_exhausted(slot, clean_model)
                if remaining > 0:
                    print(f"[KEY FAILOVER] Key slot {slot + 1} hit daily quota on {clean_model}; switching key ({remaining} remaining).")
                    continue
                raise QuotaExhaustedError(f"All Gemini API key slots exhausted daily quota ({clean_model}): {body_text[:900]}")

            if _is_transient_busy_error(resp.status_code, body_text) and attempt < self._max_retries:
                parsed_delay = _extract_retry_delay_sec(body_text, resp.headers)
                delay = (
                    min(75.0, max(2.0, parsed_delay)) + random.uniform(0.8, 2.0)
                    if parsed_delay is not None
                    else min(60.0, 5.0 * (2**attempt)) + random.uniform(0.5, 2.0)
                )
                print(f"[RETRY {attempt + 1}/{self._max_retries}] HTTP {resp.status_code} busy/TPM/RPM on {clean_model} (slot {slot + 1}), sleeping {delay:.1f}s...")
                time.sleep(delay)
                continue

            raise RuntimeError(f"Gemini Decisions REST error ({clean_model}): {last_err}")

        raise RuntimeError(f"Gemini Decisions call failed after {self._max_retries} retries: {last_err}")

    @staticmethod
    def _parse_rest_response(data: dict[str, Any]) -> LLMResponse:
        text_chunks: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        raw_parts: list[dict[str, Any]] = []

        candidates = data.get("candidates") or []
        if candidates:
            content = candidates[0].get("content") or {}
            raw_parts = list(content.get("parts") or [])
            for part in raw_parts:
                if part.get("text") and not part.get("thought"):
                    text_chunks.append(part["text"])
                fc = part.get("functionCall")
                if isinstance(fc, dict) and fc.get("name"):
                    tool_calls.append(
                        ToolCallRequest(
                            id=f"call_{uuid.uuid4().hex[:10]}",
                            name=str(fc["name"]),
                            arguments=dict(fc.get("args") or {}),
                        )
                    )

        um = data.get("usageMetadata") or {}
        usage = LLMUsage(
            prompt_tokens=int(um.get("promptTokenCount", 0) or 0),
            candidates_tokens=int(um.get("candidatesTokenCount", 0) or 0),
            thoughts_tokens=int(um.get("thoughtsTokenCount", 0) or 0),
            total_tokens=int(um.get("totalTokenCount", 0) or 0),
        )
        return LLMResponse(
            text="\n".join(text_chunks).strip(),
            tool_calls=tool_calls,
            usage=usage,
            raw_model_parts=raw_parts,
        )


class MockLLMClient:
    """Deterministic zero-cost LLM client for unit and integration tests."""

    def __init__(
        self,
        handler: Callable[[str, list[dict[str, Any]], list[dict[str, Any]] | None], LLMResponse],
        decision_handler: Callable[[str, dict[str, Any]], DecisionResponse] | None = None,
    ) -> None:
        self._handler = handler
        self._decision_handler = decision_handler
        self.calls_made = 0
        self.call_log: list[dict[str, Any]] = []

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse:
        self.calls_made += 1
        self.call_log.append(
            {
                "model": model,
                "system_prompt": system_prompt,
                "messages": messages,
                "tool_names": [t["name"] for t in (tool_schemas or [])],
            }
        )
        resp = self._handler(system_prompt, messages, tool_schemas)
        if not resp.model:
            resp.model = model
        return resp

    def decide(
        self,
        *,
        model: str = "gemini-decision-1",
        input_text: str,
        questions: dict[str, Any],
    ) -> DecisionResponse:
        self.calls_made += 1
        self.call_log.append({"model": model, "input_text": input_text, "questions": list(questions.keys())})
        if self._decision_handler is not None:
            return self._decision_handler(input_text, questions)
        answers = {}
        for qid, qcfg in questions.items():
            choices = list((qcfg.get("criteria") or {}).keys())
            first = choices[0] if choices else "yes"
            answers[qid] = {
                "type": qcfg.get("type", "choice"),
                "choice": first,
                "confidence": 0.95,
                "probabilities": {c: (0.95 if c == first else 0.05) for c in choices},
            }
        return DecisionResponse(answers=answers, usage=LLMUsage(prompt_tokens=100, candidates_tokens=0, total_tokens=100), model=model, latency_s=0.1)
