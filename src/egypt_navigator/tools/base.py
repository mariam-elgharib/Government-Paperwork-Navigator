"""Typed tool framework with Pydantic validation, structured errors, timeouts, and retries."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field, ValidationError

from egypt_navigator.observability.telemetry import (
    TOOL_CALLS_TOTAL,
    TOOL_DURATION,
    log_structured,
    traced_span,
)

InputT = TypeVar("InputT", bound=BaseModel)


class ToolError(BaseModel):
    """Structured error object returned whenever a tool fails."""

    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """Structured result envelope returned by every tool invocation."""

    ok: bool
    tool_name: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: ToolError | None = None
    duration_ms: float = 0.0
    retries_used: int = 0


class TransientToolException(RuntimeError):
    """Raised by a tool when an operation fails transiently and can be retried."""


class BaseTool(ABC, Generic[InputT]):
    """Abstract base class for all typed, validated tools."""

    name: str
    description: str
    input_model: type[InputT]
    timeout_seconds: float = 15.0
    max_retries: int = 2

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
        }

    def invoke(
        self,
        raw_input: dict[str, Any] | InputT,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> ToolResult:
        """Validate input, run with timeout and retry policy, and return structured ToolResult."""
        start = time.perf_counter()
        result: ToolResult

        with traced_span(
            f"tool.{self.name}",
            {
                "tool.name": self.name,
                "tool.timeout_seconds": timeout_seconds if timeout_seconds is not None else self.timeout_seconds,
            },
        ) as span:
            result = self._invoke_inner(
                raw_input=raw_input,
                start=start,
                timeout_seconds=timeout_seconds,
                max_retries=max_retries,
            )
            elapsed_s = max(0.0, time.perf_counter() - start)
            status_label = "ok" if result.ok else "error"
            err_code = result.error.code if result.error else "NONE"
            span.set_attribute("tool.ok", result.ok)
            span.set_attribute("tool.error_code", err_code)
            span.set_attribute("tool.retries_used", result.retries_used)
            span.set_attribute("tool.duration_ms", result.duration_ms)

            TOOL_CALLS_TOTAL.labels(
                tool=self.name, status=status_label, error_code=err_code
            ).inc()
            TOOL_DURATION.labels(tool=self.name).observe(elapsed_s)
            log_structured(
                component=f"tool.{self.name}",
                event="TOOL_INVOKED" if result.ok else "TOOL_ERROR",
                level="INFO" if result.ok else "ERROR",
                tool=self.name,
                ok=result.ok,
                error_code=err_code,
                duration_ms=result.duration_ms,
                retries_used=result.retries_used,
            )
        return result

    def _invoke_inner(
        self,
        raw_input: dict[str, Any] | InputT,
        start: float,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> ToolResult:
        try:
            validated = (
                raw_input
                if isinstance(raw_input, self.input_model)
                else self.input_model.model_validate(raw_input)
            )
        except ValidationError as exc:
            return ToolResult(
                ok=False,
                tool_name=self.name,
                error=ToolError(
                    code="VALIDATION_ERROR",
                    message=f"Invalid input for tool '{self.name}'",
                    retryable=False,
                    details={"errors": exc.errors()},
                ),
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
            )

        timeout = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        retries = max_retries if max_retries is not None else self.max_retries
        attempt = 0

        while True:
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(self._run, validated)
                    output = future.result(timeout=timeout)
                return ToolResult(
                    ok=True,
                    tool_name=self.name,
                    data=output,
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    retries_used=attempt,
                )
            except FuturesTimeoutError:
                if attempt < retries:
                    attempt += 1
                    continue
                return ToolResult(
                    ok=False,
                    tool_name=self.name,
                    error=ToolError(
                        code="TOOL_TIMEOUT",
                        message=f"Tool '{self.name}' exceeded timeout of {timeout}s",
                        retryable=True,
                        details={"timeout_seconds": timeout, "attempts": attempt + 1},
                    ),
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    retries_used=attempt,
                )
            except TransientToolException as exc:
                if attempt < retries:
                    attempt += 1
                    time.sleep(0.05 * attempt)
                    continue
                return ToolResult(
                    ok=False,
                    tool_name=self.name,
                    error=ToolError(
                        code="TRANSIENT_FAILURE",
                        message=str(exc),
                        retryable=True,
                        details={"attempts": attempt + 1},
                    ),
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    retries_used=attempt,
                )
            except ValueError as exc:
                return ToolResult(
                    ok=False,
                    tool_name=self.name,
                    error=ToolError(
                        code="DOMAIN_ERROR",
                        message=str(exc),
                        retryable=False,
                    ),
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    retries_used=attempt,
                )
            except Exception as exc:
                return ToolResult(
                    ok=False,
                    tool_name=self.name,
                    error=ToolError(
                        code="EXECUTION_ERROR",
                        message=f"Unexpected error in '{self.name}': {exc}",
                        retryable=False,
                    ),
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    retries_used=attempt,
                )

    @abstractmethod
    def _run(self, params: InputT) -> dict[str, Any]:
        """Implement tool execution with validated input."""
