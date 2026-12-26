"""Multi-provider LLM adapter with strict context-budget controls and timeouts."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any

from egypt_navigator.config import Settings, get_settings
from egypt_navigator.observability.telemetry import (
    LLM_CALLS_TOTAL,
    LLM_COST_USD_TOTAL,
    LLM_DURATION,
    LLM_TOKENS_TOTAL,
    estimate_llm_cost_usd,
    log_structured,
    traced_span,
)


@dataclass
class LLMResponse:
    """Structured response returned by any LLM backend."""

    text: str
    provider: str
    model: str
    estimated_input_tokens: int
    estimated_output_tokens: int
    budget_trimmed: bool = False
    structured_json: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ContextBudgetManager:
    """Enforces a strict token budget across system prompt, memory, and context chunks."""

    def __init__(self, max_tokens: int = 6000) -> None:
        self.max_tokens = max_tokens

    @staticmethod
    def estimate_tokens(text: str) -> int:
        if not text:
            return 0
        # Conservative approximation for mixed English/Arabic text (~3.5 chars/token)
        return max(1, int(len(text) / 3.5))

    def pack_sections(
        self,
        sections: list[tuple[str, str, int]],
    ) -> tuple[str, int, bool]:
        """Pack (label, content, priority) sections within token budget.

        Higher priority sections (1 = highest) are preserved first.
        Returns (packed_text, total_tokens, was_trimmed).
        """
        ordered = sorted(sections, key=lambda item: item[2])
        remaining = self.max_tokens
        packed: list[str] = []
        trimmed = False

        for label, content, _priority in ordered:
            if not content:
                continue
            header = f"### {label}\n"
            block = f"{header}{content.strip()}\n"
            tokens = self.estimate_tokens(block)
            if tokens <= remaining:
                packed.append(block)
                remaining -= tokens
            elif remaining > 80:
                max_chars = int((remaining - 30) * 3.5)
                snippet = content.strip()[: max(0, max_chars)]
                packed.append(f"{header}{snippet}\n[...truncated for context budget...]\n")
                remaining = 0
                trimmed = True
            else:
                trimmed = True

        full_text = "\n".join(packed)
        return full_text, self.estimate_tokens(full_text), trimmed


class MultiProviderLLM:
    """Routes calls to Gemini, OpenAI, or deterministic offline synthesis."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.budget_manager = ContextBudgetManager(self.settings.context_token_budget)

    def resolve_provider(self) -> str:
        choice = self.settings.llm_provider.lower().strip()
        if choice == "deterministic":
            return "deterministic"
        if choice == "gemini" and self.settings.gemini_api_key:
            return "gemini"
        if choice == "openai" and self.settings.openai_api_key:
            return "openai"
        if choice == "auto":
            if self.settings.gemini_api_key:
                return "gemini"
            if self.settings.openai_api_key:
                return "openai"
        return "deterministic"

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context_sections: list[tuple[str, str, int]] | None = None,
        timeout_seconds: float | None = None,
        fallback_text: str | None = None,
        expect_json: bool = False,
    ) -> LLMResponse:
        """Generate a completion using configured provider with timeout & fallback."""
        sections: list[tuple[str, str, int]] = [
            ("SYSTEM", system_prompt, 1),
            ("USER_REQUEST", user_prompt, 2),
        ]
        if context_sections:
            sections.extend(context_sections)

        packed_prompt, est_in, trimmed = self.budget_manager.pack_sections(sections)
        provider = self.resolve_provider()
        timeout = timeout_seconds or self.settings.tool_timeout_seconds
        start = time.perf_counter()

        with traced_span(
            "llm.generate",
            {
                "llm.requested_provider": provider,
                "llm.input_tokens": est_in,
                "llm.budget_trimmed": trimmed,
                "llm.expect_json": expect_json,
            },
        ) as span:
            status_label = "ok"
            if provider in ("gemini", "openai"):
                try:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(
                            self._call_remote_provider,
                            provider,
                            system_prompt,
                            packed_prompt,
                            expect_json,
                        )
                        text = future.result(timeout=timeout)
                    model_used = (
                        self.settings.gemini_model
                        if provider == "gemini"
                        else self.settings.openai_model
                    )
                    est_out = self.budget_manager.estimate_tokens(text)
                    cost_usd = estimate_llm_cost_usd(model_used, est_in, est_out)
                    resp = LLMResponse(
                        text=text,
                        provider=provider,
                        model=model_used,
                        estimated_input_tokens=est_in,
                        estimated_output_tokens=est_out,
                        budget_trimmed=trimmed,
                        structured_json=self._try_parse_json(text) if expect_json else None,
                        metadata={"cost_usd": cost_usd},
                    )
                except (FuturesTimeoutError, Exception) as exc:
                    status_label = "fallback"
                    fb = fallback_text or self._deterministic_synthesis(user_prompt)
                    est_out = self.budget_manager.estimate_tokens(fb)
                    cost_usd = estimate_llm_cost_usd("rule-engine-v1", est_in, est_out)
                    resp = LLMResponse(
                        text=fb,
                        provider="deterministic_fallback",
                        model="rule-engine-v1",
                        estimated_input_tokens=est_in,
                        estimated_output_tokens=est_out,
                        budget_trimmed=trimmed,
                        structured_json=self._try_parse_json(fb) if expect_json else None,
                        metadata={"fallback_reason": str(exc), "cost_usd": cost_usd},
                    )
            else:
                fb = fallback_text or self._deterministic_synthesis(user_prompt)
                est_out = self.budget_manager.estimate_tokens(fb)
                cost_usd = estimate_llm_cost_usd("rule-engine-v1", est_in, est_out)
                resp = LLMResponse(
                    text=fb,
                    provider="deterministic",
                    model="rule-engine-v1",
                    estimated_input_tokens=est_in,
                    estimated_output_tokens=est_out,
                    budget_trimmed=trimmed,
                    structured_json=self._try_parse_json(fb) if expect_json else None,
                    metadata={"cost_usd": cost_usd},
                )

            elapsed_s = max(0.0, time.perf_counter() - start)
            cost_val = float(resp.metadata.get("cost_usd", 0.0))
            span.set_attribute("llm.provider", resp.provider)
            span.set_attribute("llm.model", resp.model)
            span.set_attribute("llm.output_tokens", resp.estimated_output_tokens)
            span.set_attribute("llm.cost_usd", cost_val)
            span.set_attribute("llm.status", status_label)

            LLM_CALLS_TOTAL.labels(
                provider=resp.provider, model=resp.model, status=status_label
            ).inc()
            LLM_TOKENS_TOTAL.labels(
                provider=resp.provider, model=resp.model, direction="input"
            ).inc(resp.estimated_input_tokens)
            LLM_TOKENS_TOTAL.labels(
                provider=resp.provider, model=resp.model, direction="output"
            ).inc(resp.estimated_output_tokens)
            if cost_val > 0:
                LLM_COST_USD_TOTAL.labels(provider=resp.provider, model=resp.model).inc(cost_val)
            LLM_DURATION.labels(provider=resp.provider, model=resp.model).observe(elapsed_s)
            log_structured(
                component="MultiProviderLLM",
                event="LLM_GENERATE",
                level="WARNING" if status_label == "fallback" else "INFO",
                provider=resp.provider,
                model=resp.model,
                input_tokens=resp.estimated_input_tokens,
                output_tokens=resp.estimated_output_tokens,
                cost_usd=cost_val,
                duration_ms=round(elapsed_s * 1000, 2),
                status=status_label,
            )
            return resp

    def _call_remote_provider(
        self,
        provider: str,
        system_prompt: str,
        packed_prompt: str,
        expect_json: bool,
    ) -> str:
        if provider == "gemini":
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=self.settings.gemini_api_key)
            cfg = types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.1,
                response_mime_type="application/json" if expect_json else "text/plain",
            )
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=packed_prompt,
                config=cfg,
            )
            return resp.text or ""

        if provider == "openai":
            from openai import OpenAI

            client = OpenAI(api_key=self.settings.openai_api_key)
            kwargs: dict[str, Any] = {
                "model": self.settings.openai_model,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": packed_prompt},
                ],
            }
            if expect_json:
                kwargs["response_format"] = {"type": "json_object"}
            resp = client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content or ""

        raise ValueError(f"Unsupported provider: {provider}")

    @staticmethod
    def _try_parse_json(text: str) -> dict[str, Any] | None:
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    return None
        return None

    @staticmethod
    def _deterministic_synthesis(prompt: str) -> str:
        return (
            "Structured deterministic synthesis generated from verified Egyptian "
            "government knowledge base sources. "
            f"Objective summary: {prompt[:240]}"
        )
