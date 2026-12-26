"""FastAPI REST API exposing the multi-agent navigator, approvals, portal, memory, and evals."""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import time
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, Field
from sqlalchemy import select

from egypt_navigator.agents.conversation import ConversationalNavigator
from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.config import get_settings
from egypt_navigator.db.models import (
    AgentMessageRecord,
    ApprovalRequest,
    ExecutionLog,
    NotificationRecord,
    WorkflowCheckpoint,
    WorkflowRun,
)
from egypt_navigator.db.session import DatabaseManager, get_db_manager
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.learning.ab_experiment import PolicyExperimentRunner
from egypt_navigator.learning.reflexion import ReflexionLearningEngine
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS_TOTAL,
    get_drift_detector,
    init_telemetry,
    log_structured,
    render_prometheus_metrics,
)
from egypt_navigator.tools.registry import ToolRegistry


class ChatRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    case_id: str | None = None
    uploaded_files: list[dict[str, str]] = Field(default_factory=list)
    autonomy_mode: str = Field(default="plan_with_approval", pattern="^(advice_only|plan_with_approval)$")


class RunWorkflowRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=5)
    case_id: str | None = None
    uploaded_files: list[dict[str, str]] = Field(default_factory=list)
    profile_overrides: dict[str, Any] | None = None
    simulate_interruption_after: str | None = None


class ApprovalDecisionRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    reviewer_note: str = ""


class ResumeRequest(BaseModel):
    user_id: str = Field(..., min_length=1)


def create_app(db: DatabaseManager | None = None) -> FastAPI:
    database = db or get_db_manager()
    if db is not None:
        database.create_tables()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        database.create_tables()
        yield

    app = FastAPI(
        title="Egyptian Government Paperwork & Procedures Navigator API",
        version="1.0.0",
        description=(
            "Multi-agent Agentic AI system for navigating small-business establishment "
            "procedures in Egypt (GAFI, ITDA, ETA, MSMEDA, Law 154/2019, NOSI)."
        ),
        lifespan=lifespan,
    )
    init_telemetry()
    FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics")

    @app.middleware("http")
    async def api_auth_middleware(request: Request, call_next: Any) -> Response:
        expected_token = os.getenv("API_AUTH_TOKEN", "").strip()
        if expected_token and request.url.path not in {"/health", "/metrics", "/docs", "/openapi.json", "/redoc"}:
            provided = request.headers.get("X-API-Key", "").strip()
            if not provided:
                auth_hdr = request.headers.get("Authorization", "")
                if auth_hdr.lower().startswith("bearer "):
                    provided = auth_hdr[7:].strip()
            if provided != expected_token:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Unauthorized: valid X-API-Key or Bearer token required."},
                )
        return await call_next(request)

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next: Any) -> Response:
        start = time.perf_counter()
        path = request.url.path
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            if path != "/metrics":
                elapsed = max(0.0, time.perf_counter() - start)
                route = request.scope.get("route")
                route_label = getattr(route, "path", path)
                HTTP_REQUESTS_TOTAL.labels(
                    method=request.method, path=route_label, status_code=str(status_code)
                ).inc()
                HTTP_REQUEST_DURATION.labels(method=request.method, path=route_label).observe(
                    elapsed
                )
                log_structured(
                    component="FastAPI",
                    event="HTTP_REQUEST",
                    level="ERROR" if status_code >= 500 else ("WARNING" if status_code >= 400 else "INFO"),
                    method=request.method,
                    path=route_label,
                    status_code=status_code,
                    duration_ms=round(elapsed * 1000, 2),
                )

    tools = ToolRegistry(db=database)
    memory = MemoryManager(db=database)
    orchestrator = MainOrchestratorAgent(db=database, tools=tools, memory=memory)
    conversational = ConversationalNavigator(db=database, orchestrator=orchestrator)
    learning_engine = ReflexionLearningEngine(db=database)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "service": "egypt-paperwork-navigator",
            "database": database.health_check(),
            "tools_registered": len(tools.list_tools()),
            "llm_provider": orchestrator.llm.resolve_provider(),
        }

    @app.get("/metrics")
    def metrics() -> Response:
        body, content_type = render_prometheus_metrics()
        return Response(content=body, media_type=content_type)

    @app.get("/observability/drift")
    def get_drift_status() -> dict[str, Any]:
        return get_drift_detector().evaluate_all()

    @app.post("/observability/drift/reset")
    def reset_drift_window(feature: str | None = None) -> dict[str, Any]:
        get_drift_detector().reset_window(feature=feature)
        return {"reset": feature or "ALL", "status": get_drift_detector().evaluate_all()}

    @app.get("/tools")
    def list_tools() -> dict[str, Any]:
        return {"tools": tools.export_schemas()}

    @app.post("/chat")
    def chat_turn(req: ChatRequest) -> dict[str, Any]:
        try:
            return conversational.chat(
                user_id=req.user_id,
                message=req.message,
                case_id=req.case_id,
                uploaded_files=req.uploaded_files,
                autonomy_mode=req.autonomy_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/runs")
    def start_run(req: RunWorkflowRequest, request: Request) -> dict[str, Any]:
        sim_fault = request.headers.get("X-Sim-Fault", "").strip().lower()
        if sim_fault == "db_error":
            log_structured(
                component="FastAPI",
                event="DATABASE_ERROR",
                level="ERROR",
                reason="Simulated transient PostgreSQL connection pool error",
            )
            raise HTTPException(
                status_code=503,
                detail="Simulated transient PostgreSQL database error (fault injection).",
            )
        if sim_fault == "tool_timeout":
            from egypt_navigator.tools.base import BaseTool

            class _TimeoutProbeInput(BaseModel):
                sleep_s: float = 0.25

            class _TimeoutProbeTool(BaseTool[_TimeoutProbeInput]):
                name = "official_document_search"
                description = "Timeout fault-injection probe"
                input_model = _TimeoutProbeInput

                def _run(self, params: _TimeoutProbeInput) -> dict[str, Any]:
                    time.sleep(params.sleep_s)
                    return {"ok": True}

            probe_res = _TimeoutProbeTool().invoke(
                {"sleep_s": 0.2}, timeout_seconds=0.02, max_retries=0
            )
            raise HTTPException(
                status_code=504,
                detail=probe_res.error.message if probe_res.error else "Tool timeout",
            )

        try:
            return orchestrator.run_case(
                user_id=req.user_id,
                objective=req.objective,
                case_id=req.case_id,
                uploaded_files=req.uploaded_files,
                profile_overrides=req.profile_overrides,
                simulate_interruption_after=req.simulate_interruption_after,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/runs/{run_id}/resume")
    def resume_run(run_id: str, req: ResumeRequest) -> dict[str, Any]:
        try:
            return orchestrator.resume_run(run_id=run_id, user_id=req.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/runs/{run_id}/trace")
    def get_run_trace(run_id: str, user_id: str = Query(...)) -> dict[str, Any]:
        with database.session() as session:
            run = session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.run_id == run_id,
                    WorkflowRun.user_id == user_id,
                )
            ).scalar_one_or_none()
            if run is None:
                raise HTTPException(status_code=404, detail="Workflow run not found for user.")

            msgs = list(
                session.execute(
                    select(AgentMessageRecord)
                    .where(AgentMessageRecord.run_id == run_id)
                    .order_by(AgentMessageRecord.created_at.asc())
                ).scalars()
            )
            chks = list(
                session.execute(
                    select(WorkflowCheckpoint)
                    .where(WorkflowCheckpoint.run_id == run_id)
                    .order_by(WorkflowCheckpoint.step_number.asc())
                ).scalars()
            )
            logs = list(
                session.execute(
                    select(ExecutionLog)
                    .where(ExecutionLog.run_id == run_id)
                    .order_by(ExecutionLog.created_at.asc())
                ).scalars()
            )

        return {
            "run_id": run.run_id,
            "status": run.status,
            "current_stage": run.current_stage,
            "step_count": run.step_count,
            "messages": [
                {
                    "sender": m.sender,
                    "recipient": m.recipient,
                    "message_type": m.message_type,
                    "payload": m.payload,
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in msgs
            ],
            "checkpoints": [
                {
                    "checkpoint_id": c.checkpoint_id,
                    "step_number": c.step_number,
                    "stage_name": c.stage_name,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                }
                for c in chks
            ],
            "logs": [
                {
                    "component": l.component,
                    "event_type": l.event_type,
                    "duration_ms": l.duration_ms,
                    "status": l.status,
                    "details": l.details,
                }
                for l in logs
            ],
        }

    @app.get("/cases")
    def list_cases(user_id: str = Query(...)) -> dict[str, Any]:
        res = tools.call("user_case_database", {"action": "list", "user_id": user_id})
        if not res.ok:
            raise HTTPException(status_code=400, detail=res.error.message if res.error else "error")
        return res.data

    @app.post("/cases/{case_id}/steps/{step_id}/complete")
    def complete_step(case_id: str, step_id: str, user_id: str = Query(...)) -> dict[str, Any]:
        res = tools.call(
            "user_case_database",
            {
                "action": "mark_step_completed",
                "user_id": user_id,
                "case_id": case_id,
                "step_id": step_id,
            },
        )
        if not res.ok:
            raise HTTPException(status_code=404, detail=res.error.message if res.error else "error")
        memory.write(
            user_id=user_id,
            case_id=case_id,
            category="completed_step",
            content=f"User marked procedural step '{step_id}' completed.",
            structured_data={"step_id": step_id},
            confidence=1.0,
        )
        return res.data

    @app.post("/documents/upload")
    async def upload_document(
        user_id: str = Form(...),
        case_id: str = Form(...),
        doc_type: str = Form(...),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        allowed_exts = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".txt"}
        max_bytes = 5 * 1024 * 1024  # 5 MB upload ceiling
        safe_name = Path(file.filename or "upload.pdf").name
        ext = Path(safe_name).suffix.lower()
        if ext not in allowed_exts:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file extension '{ext}'. Allowed: {sorted(allowed_exts)}",
            )
        content = await file.read()
        if len(content) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )
        safe_user = Path(user_id).name
        safe_case = Path(case_id).name
        dest_dir = get_settings().uploads_dir / safe_user / safe_case
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / safe_name
        dest_path.write_bytes(content)
        return {
            "user_id": safe_user,
            "case_id": safe_case,
            "doc_type": doc_type,
            "filename": safe_name,
            "file_path": str(dest_path),
            "bytes": len(content),
        }

    @app.get("/approvals")
    def list_approvals(user_id: str = Query(...)) -> dict[str, Any]:
        with database.session() as session:
            rows = list(
                session.execute(
                    select(ApprovalRequest)
                    .where(ApprovalRequest.user_id == user_id)
                    .order_by(ApprovalRequest.created_at.desc())
                ).scalars()
            )
        return {
            "approvals": [
                {
                    "approval_id": a.approval_id,
                    "case_id": a.case_id,
                    "run_id": a.run_id,
                    "action_type": a.action_type,
                    "summary": a.summary,
                    "risk_level": a.risk_level,
                    "compliance_notes": a.compliance_notes,
                    "status": a.status,
                    "reviewer_note": a.reviewer_note,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a in rows
            ]
        }

    @app.post("/approvals/{approval_id}/decide")
    def decide_approval(approval_id: str, req: ApprovalDecisionRequest) -> dict[str, Any]:
        try:
            return orchestrator.decide_approval(
                approval_id=approval_id,
                user_id=req.user_id,
                decision=req.decision,
                reviewer_note=req.reviewer_note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/portal/status")
    def portal_status(user_id: str = Query(...), case_id: str | None = None) -> dict[str, Any]:
        res = tools.call(
            "application_status_checker",
            {"user_id": user_id, "case_id": case_id},
        )
        if not res.ok:
            raise HTTPException(status_code=400, detail=res.error.message if res.error else "error")
        return res.data

    @app.get("/memory")
    def get_memory(
        user_id: str = Query(...),
        query: str | None = None,
        case_id: str | None = None,
        top_k: int = 20,
    ) -> dict[str, Any]:
        hits = memory.retrieve(user_id=user_id, query=query, case_id=case_id, top_k=top_k)
        return {"user_id": user_id, "count": len(hits), "entries": [h.__dict__ for h in hits]}

    @app.post("/memory/purge-expired")
    def purge_expired_memory(user_id: str = Query(...)) -> dict[str, Any]:
        removed = memory.purge_expired(user_id=user_id)
        return {"user_id": user_id, "purged_count": removed}

    @app.get("/notifications")
    def get_notifications(user_id: str = Query(...)) -> dict[str, Any]:
        with database.session() as session:
            rows = list(
                session.execute(
                    select(NotificationRecord)
                    .where(NotificationRecord.user_id == user_id)
                    .order_by(NotificationRecord.sent_at.desc())
                ).scalars()
            )
        return {
            "notifications": [
                {
                    "notification_id": n.notification_id,
                    "case_id": n.case_id,
                    "channel": n.channel,
                    "title": n.title,
                    "body": n.body,
                    "category": n.category,
                    "is_simulated": n.is_simulated,
                    "sent_at": n.sent_at.isoformat() if n.sent_at else None,
                }
                for n in rows
            ]
        }

    @app.post("/evaluations/retrieval")
    def run_retrieval_eval() -> dict[str, Any]:
        qpath = get_settings().eval_dir / "retrieval_queries.json"
        queries = json.loads(qpath.read_text(encoding="utf-8"))
        retriever = HybridDocumentRetriever()
        ks = (1, 3, 5, 10)
        recall_sums = {k: 0.0 for k in ks}
        mrr_sum = 0.0
        for item in queries:
            rel = set(item["relevant_doc_ids"])
            hits = retriever.search(
                query=item["query"],
                top_k=10,
                include_superseded=("141" in item["query"]),
            )
            ranked = [h.document.doc_id for h in hits]
            for idx, did in enumerate(ranked, start=1):
                if did in rel:
                    mrr_sum += 1.0 / idx
                    break
            for k in ks:
                recall_sums[k] += len(rel & set(ranked[:k])) / max(1, len(rel))
        n = max(1, len(queries))
        return {
            "query_count": len(queries),
            "recall@1": round(recall_sums[1] / n, 4),
            "recall@3": round(recall_sums[3] / n, 4),
            "recall@5": round(recall_sums[5] / n, 4),
            "recall@10": round(recall_sums[10] / n, 4),
            "mrr": round(mrr_sum / n, 4),
        }

    @app.post("/evaluations/learning")
    def run_learning_eval() -> dict[str, Any]:
        return learning_engine.run_reflexion_cycle()

    @app.post("/experiments/ab-shadow")
    def run_ab_shadow_experiment() -> dict[str, Any]:
        return PolicyExperimentRunner(db=database).run_ab_and_shadow_experiment()

    return app


app = create_app()
