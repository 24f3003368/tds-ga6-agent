"""Multimodal tool-calling LLM client (Gemini, OpenAI-compatible, Anthropic)."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    raw_assistant_message: dict[str, Any]


def _parse_json_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"raw": raw}
    return {}


def sanitize_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    allowed_keys = {"type", "description", "enum", "items", "properties", "required"}
    cleaned: dict[str, Any] = {}
    for k, v in schema.items():
        if k not in allowed_keys:
            continue
        if k == "properties" and isinstance(v, dict):
            cleaned[k] = {pk: sanitize_gemini_schema(pv) for pk, pv in v.items() if isinstance(pv, dict)}
        elif k == "items" and isinstance(v, dict):
            cleaned[k] = sanitize_gemini_schema(v)
        else:
            cleaned[k] = v
    if "type" not in cleaned and "properties" not in cleaned:
        cleaned["type"] = "string"
    return cleaned


class LLMClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.http = httpx.AsyncClient(timeout=90.0)

    async def close(self) -> None:
        await self.http.aclose()

    async def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        models_to_try = [self.settings.llm_model]
        if self.settings.llm_provider == "gemini" and self.settings.llm_model != "gemini-3.5-flash-lite":
            models_to_try.append("gemini-3.5-flash-lite")

        last_exc: Exception | None = None
        for model in models_to_try:
            for attempt in range(3):
                try:
                    if self.settings.llm_provider == "gemini":
                        return await self._complete_gemini(system_prompt, messages, tools, model=model)
                    if self.settings.llm_provider == "anthropic":
                        return await self._complete_anthropic(system_prompt, messages, tools, model=model)
                    return await self._complete_openai(system_prompt, messages, tools, model=model)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    last_exc = RuntimeError(f"LLM API error {exc.response.status_code} ({model}): {exc.response.text[:500]}")
                    break
                except httpx.TransportError as exc:
                    if attempt < 2:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    last_exc = exc
                    break
        assert last_exc is not None
        raise last_exc

    async def _complete_openai(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
    ) -> LLMResponse:
        oai_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            if m.get("role") == "user_image":
                oai_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": m.get("caption", "Screenshot:")},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{m['image_b64']}"},
                            },
                        ],
                    }
                )
            else:
                oai_messages.append(m)

        payload = {
            "model": model or self.settings.llm_model,
            "messages": oai_messages,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in tools
            ],
            "tool_choice": "auto",
            "max_tokens": self.settings.llm_max_tokens,
            "temperature": 0.2,
        }
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        resp = await self.http.post(f"{self.settings.llm_base_url}/chat/completions", json=payload, headers=headers)
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]
        tcalls = [
            ToolCall(
                id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                name=(tc.get("function") or {}).get("name", ""),
                arguments=_parse_json_args((tc.get("function") or {}).get("arguments")),
            )
            for tc in (msg.get("tool_calls") or [])
        ]
        return LLMResponse(text=(msg.get("content") or "").strip(), tool_calls=tcalls, raw_assistant_message=msg)

    async def _complete_gemini(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
    ) -> LLMResponse:
        contents: list[dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": str(m.get("content", ""))}]})
            elif role == "user_image":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {"text": m.get("caption", "Screenshot:")},
                            {"inlineData": {"mimeType": "image/png", "data": m["image_b64"]}},
                        ],
                    }
                )
            elif role == "assistant":
                if "gemini_parts" in m:
                    contents.append({"role": "model", "parts": m["gemini_parts"]})
                else:
                    contents.append({"role": "model", "parts": [{"text": str(m.get("content", ""))}]})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m["name"],
                                    "response": {"result": m["content"]},
                                }
                            }
                        ],
                    }
                )

        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "tools": [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t["description"],
                            "parameters": sanitize_gemini_schema(t["parameters"]),
                        }
                        for t in tools
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": self.settings.llm_max_tokens},
        }
        url = f"{self.settings.llm_base_url}/models/{model or self.settings.llm_model}:generateContent"
        resp = await self.http.post(url, params={"key": self.settings.llm_api_key}, json=payload)
        resp.raise_for_status()
        parts = resp.json()["candidates"][0]["content"].get("parts", [])
        text_parts: list[str] = []
        tcalls: list[ToolCall] = []
        for p in parts:
            if "text" in p:
                text_parts.append(p["text"])
            if "functionCall" in p:
                fc = p["functionCall"]
                tcalls.append(
                    ToolCall(
                        id=f"call_{uuid.uuid4().hex[:8]}",
                        name=fc["name"],
                        arguments=_parse_json_args(fc.get("args")),
                    )
                )
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tcalls,
            raw_assistant_message={"role": "assistant", "gemini_parts": parts},
        )

    async def _complete_anthropic(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
    ) -> LLMResponse:
        ant_messages: list[dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "user":
                ant_messages.append({"role": "user", "content": str(m.get("content", ""))})
            elif role == "user_image":
                ant_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": m.get("caption", "Screenshot:")},
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": "image/png", "data": m["image_b64"]},
                            },
                        ],
                    }
                )
            elif role == "assistant":
                ant_messages.append({"role": "assistant", "content": m.get("anthropic_content", m.get("content", ""))})
            elif role == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": str(m["content"])}
                if ant_messages and ant_messages[-1]["role"] == "user" and isinstance(ant_messages[-1]["content"], list):
                    ant_messages[-1]["content"].append(block)
                else:
                    ant_messages.append({"role": "user", "content": [block]})

        payload = {
            "model": model or self.settings.llm_model,
            "max_tokens": self.settings.llm_max_tokens,
            "system": system_prompt,
            "messages": ant_messages,
            "tools": [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in tools
            ],
            "temperature": 0.2,
        }
        headers = {
            "x-api-key": self.settings.llm_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        resp = await self.http.post(f"{self.settings.llm_base_url}/messages", json=payload, headers=headers)
        resp.raise_for_status()
        blocks = resp.json().get("content", [])
        text_parts: list[str] = []
        tcalls: list[ToolCall] = []
        for b in blocks:
            if b.get("type") == "text":
                text_parts.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                tcalls.append(ToolCall(id=b["id"], name=b["name"], arguments=_parse_json_args(b.get("input"))))
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tcalls,
            raw_assistant_message={"role": "assistant", "anthropic_content": blocks},
        )
