"""
Gemini API Client for Quantioa Deep Research and Sentiment Engine.

Integrates with Google AI Studio using Gemini 3.8 Flash on Extended Mode
with native JSON schema validation and reasoning/thinking budgets.
Zero external subscription costs (100% free under Google AI Studio tier).
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

import httpx

from quantioa.config import settings

logger = logging.getLogger(__name__)


class GeminiClient:
    """Async client for Google Gemini 3.8 Flash in extended thinking mode."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        thinking_budget: int = 2048,
    ) -> None:
        self.api_keys: List[str] = []
        if api_key is not None:
            if api_key:
                self.api_keys.append(api_key)
        else:
            primary_k = os.getenv("GEMINI_API_KEY") or getattr(settings, "gemini_api_key", "")
            if primary_k:
                self.api_keys.append(primary_k)
            for i in range(1, 11):
                k = os.getenv(f"GEMINI_API_KEY_{i:02d}")
                if k and k not in self.api_keys:
                    self.api_keys.append(k)
            try:
                from pathlib import Path
                local_env = Path(".env.llm-router.local")
                if local_env.exists():
                    for line in local_env.read_text().splitlines():
                        if "GEMINI_API_KEY" in line and "=" in line and not line.strip().startswith("#"):
                            val = line.split("=", 1)[1].strip()
                            if val and val not in self.api_keys:
                                self.api_keys.append(val)
            except Exception:
                pass

        # Prioritize Google AI Studio keys (starts with AIzaSy)
        valid_studio_keys = [k for k in self.api_keys if k.startswith("AIzaSy")]
        other_keys = [k for k in self.api_keys if not k.startswith("AIzaSy")]
        self.api_keys = valid_studio_keys + other_keys

        self.api_key = self.api_keys[0] if self.api_keys else (api_key or "")
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
        self.base_url = (
            base_url
            or os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
        ).rstrip("/")
        self.timeout = timeout or 60.0
        self.thinking_budget = thinking_budget

    @property
    def is_configured(self) -> bool:
        """Returns True if a valid API key is present."""
        return bool(self.api_key and len(self.api_key.strip()) > 5)

    def _convert_messages_to_gemini(
        self, messages: List[Dict[str, str]]
    ) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """Convert OpenAI-style message dicts to Gemini system_instruction and contents."""
        system_instruction = None
        contents: List[Dict[str, Any]] = []

        system_parts = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_parts.append(content)
            elif role in ("user", "human"):
                contents.append({
                    "role": "user",
                    "parts": [{"text": content}],
                })
            elif role in ("assistant", "model"):
                contents.append({
                    "role": "model",
                    "parts": [{"text": content}],
                })

        if system_parts:
            system_instruction = {
                "parts": [{"text": "\n\n".join(system_parts)}]
            }

        if not contents and system_parts:
            contents = [{"role": "user", "parts": [{"text": "Proceed."}]}]

        return system_instruction, contents

    async def generate_content(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.1,
        response_mime_type: Optional[str] = None,
        thinking_budget: Optional[int] = None,
    ) -> str:
        """Call Gemini generateContent endpoint."""
        if not self.is_configured:
            raise ValueError(
                "Gemini API key not configured. Set GEMINI_API_KEY in environment or .env"
            )

        active_model = (model or self.model).replace("models/", "")
        candidate_models = [active_model]
        for fm in ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]:
            if fm not in candidate_models:
                candidate_models.append(fm)

        sys_inst, contents = self._convert_messages_to_gemini(messages)

        generation_config: Dict[str, Any] = {
            "temperature": temperature,
        }
        if response_mime_type:
            generation_config["responseMimeType"] = response_mime_type

        tb = thinking_budget if thinking_budget is not None else self.thinking_budget
        if tb and tb > 0:
            generation_config["thinkingConfig"] = {"thinkingBudget": tb}

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": generation_config,
        }
        if sys_inst:
            payload["systemInstruction"] = sys_inst

        headers = {
            "Content-Type": "application/json",
        }

        keys_to_try = self.api_keys or [self.api_key]
        last_error = None

        for cur_model in candidate_models:
            for k in keys_to_try:
                endpoint = f"{self.base_url}/models/{cur_model}:generateContent?key={k.strip()}"
                try:
                    async with httpx.AsyncClient(timeout=self.timeout) as client:
                        resp = await client.post(endpoint, json=payload, headers=headers)
                        if resp.status_code == 429:
                            logger.warning(
                                "Gemini 429 rate limit on model %s with key %s... Rotating.",
                                cur_model,
                                k[:8],
                            )
                            last_error = resp.text
                            continue
                        elif resp.status_code != 200:
                            logger.error("Gemini API error (%d): %s", resp.status_code, resp.text)
                            resp.raise_for_status()

                        data = resp.json()
                        candidates = data.get("candidates", [])
                        if not candidates:
                            continue

                        parts = candidates[0].get("content", {}).get("parts", [])
                        non_thought_texts = [
                            p.get("text", "") for p in parts if not p.get("thought", False) and "text" in p
                        ]
                        if not non_thought_texts:
                            all_texts = [p.get("text", "") for p in parts if "text" in p]
                            return "\n".join(all_texts).strip()

                        return "\n".join(non_thought_texts).strip()
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        last_error = e
                        continue
                    raise

        if last_error:
            raise RuntimeError(f"All Gemini models and keys exhausted. Last error: {last_error}")
        raise ValueError("No candidates returned from Gemini API")

    async def generate_json(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.1,
        thinking_budget: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Send chat completion and parse structured JSON result."""
        text = await self.generate_content(
            messages=messages,
            model=model,
            temperature=temperature,
            response_mime_type="application/json",
            thinking_budget=thinking_budget,
        )
        text = text.strip()
        if text.startswith("```"):
            first_newline = text.index("\n") if "\n" in text else len(text)
            text = text[first_newline + 1 :]
            if text.rstrip().endswith("```"):
                text = text.rstrip()[:-3].rstrip()

        try:
            return json.loads(text)
        except json.JSONDecodeError as decode_err:
            logger.warning(
                "Gemini JSON parse failed (%s), attempting regex repair on %d chars...",
                decode_err,
                len(text),
            )
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            raise
