"""Central registry for all 10 typed, validated tools with least-privilege per-agent RBAC."""

from __future__ import annotations

from typing import Any

from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.observability.telemetry import (
    SECURITY_EVENTS_TOTAL,
    TOOL_CALLS_TOTAL,
    log_structured,
)
from egypt_navigator.tools.base import BaseTool, ToolError, ToolResult
from egypt_navigator.tools.case_database import UserCaseDatabaseTool
from egypt_navigator.tools.checklist_generator import ApplicationChecklistGeneratorTool
from egypt_navigator.tools.dependency_planner import ProceduralDependencyPlannerTool
from egypt_navigator.tools.notification_simulator import NotificationSimulatorTool
from egypt_navigator.tools.ocr_tool import OCRDocumentReaderTool
from egypt_navigator.tools.official_search import OfficialDocumentSearchTool
from egypt_navigator.tools.pdf_extractor import PDFDocumentExtractorTool
from egypt_navigator.tools.requirement_checker import DocumentRequirementCheckerTool
from egypt_navigator.tools.simulated_portal import SimulatedGovernmentPortalTool
from egypt_navigator.tools.status_checker import ApplicationStatusCheckerTool

# Least-privilege RBAC policy: each agent may ONLY invoke tools required for its role.
AGENT_TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "ResearchAgent": frozenset({"official_document_search"}),
    "DocumentVerificationAgent": frozenset(
        {
            "pdf_document_extractor",
            "ocr_document_reader",
            "document_requirement_checker",
        }
    ),
    "PlanningAgent": frozenset(
        {
            "application_checklist_generator",
            "procedural_dependency_planner",
        }
    ),
    "ComplianceSecurityAgent": frozenset(),
    "ConversationalNavigator": frozenset(
        {
            "official_document_search",
            "user_case_database",
        }
    ),
    "MainOrchestratorAgent": frozenset(
        {
            "user_case_database",
            "simulated_government_portal",
            "application_status_checker",
            "notification_simulator",
        }
    ),
    "MCPServer": frozenset(
        {
            "official_document_search",
            "pdf_document_extractor",
            "ocr_document_reader",
            "document_requirement_checker",
            "application_checklist_generator",
            "procedural_dependency_planner",
            "user_case_database",
            "simulated_government_portal",
            "application_status_checker",
            "notification_simulator",
        }
    ),
}


class ScopedToolRegistry:
    """Least-privilege proxy binding every tool call to a specific caller_agent identity."""

    def __init__(self, registry: ToolRegistry, caller_agent: str) -> None:
        self._registry = registry
        self.caller_agent = caller_agent

    def list_tools(self) -> list[str]:
        allowed = AGENT_TOOL_ALLOWLIST.get(self.caller_agent)
        if allowed is None:
            return []
        return sorted(name for name in self._registry.list_tools() if name in allowed)

    def call(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> ToolResult:
        return self._registry.call(
            name=name,
            arguments=arguments,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            caller_agent=self.caller_agent,
        )


class ToolRegistry:
    """Manages typed tool registration, schema export, RBAC, and structured invocation."""

    def __init__(
        self,
        db: DatabaseManager,
        retriever: HybridDocumentRetriever | None = None,
    ) -> None:
        self._tools: dict[str, BaseTool[Any]] = {}
        for tool in [
            OfficialDocumentSearchTool(retriever=retriever),
            PDFDocumentExtractorTool(),
            OCRDocumentReaderTool(),
            DocumentRequirementCheckerTool(),
            ApplicationChecklistGeneratorTool(),
            ProceduralDependencyPlannerTool(),
            UserCaseDatabaseTool(db=db),
            SimulatedGovernmentPortalTool(db=db),
            ApplicationStatusCheckerTool(db=db),
            NotificationSimulatorTool(db=db),
        ]:
            self.register(tool)

    def register(self, tool: BaseTool[Any]) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool[Any] | None:
        return self._tools.get(name)

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def for_agent(self, caller_agent: str) -> ScopedToolRegistry:
        """Return a least-privilege registry proxy restricted to caller_agent's allowlist."""
        return ScopedToolRegistry(self, caller_agent=caller_agent)

    def export_schemas(self) -> list[dict[str, Any]]:
        return [self._tools[name].schema() for name in self.list_tools()]

    def is_allowed(self, caller_agent: str, tool_name: str) -> bool:
        allowed = AGENT_TOOL_ALLOWLIST.get(caller_agent)
        if allowed is None:
            return False
        return tool_name in allowed

    def call(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        caller_agent: str | None = None,
    ) -> ToolResult:
        if caller_agent is not None and not self.is_allowed(caller_agent, name):
            SECURITY_EVENTS_TOTAL.labels(
                event_type="rbac_tool_denied", severity="high"
            ).inc()
            TOOL_CALLS_TOTAL.labels(
                tool=name, status="error", error_code="PERMISSION_DENIED"
            ).inc()
            log_structured(
                component="ToolRegistry.RBAC",
                event="RBAC_TOOL_DENIED",
                level="WARNING",
                caller_agent=caller_agent,
                requested_tool=name,
                allowed_tools=sorted(AGENT_TOOL_ALLOWLIST.get(caller_agent, frozenset())),
            )
            return ToolResult(
                ok=False,
                tool_name=name,
                error=ToolError(
                    code="PERMISSION_DENIED",
                    message=(
                        f"Least-privilege RBAC denied: agent '{caller_agent}' is not "
                        f"permitted to invoke tool '{name}'."
                    ),
                    retryable=False,
                    details={
                        "caller_agent": caller_agent,
                        "allowed_tools": sorted(AGENT_TOOL_ALLOWLIST.get(caller_agent, frozenset())),
                    },
                ),
            )

        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False,
                tool_name=name,
                error=ToolError(
                    code="UNKNOWN_TOOL",
                    message=f"Tool '{name}' is not registered.",
                    retryable=False,
                    details={"available_tools": self.list_tools()},
                ),
            )
        return tool.invoke(
            arguments,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
