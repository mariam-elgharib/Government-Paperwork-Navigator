"""Typer + Rich CLI for the Egyptian Government Paperwork Navigator."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.config import get_settings
from egypt_navigator.db.session import get_db_manager
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.learning.reflexion import ReflexionLearningEngine

app = typer.Typer(help="Egyptian Government Paperwork & Procedures Navigator CLI")
console = Console()


@app.command("init-db")
def init_db() -> None:
    """Create all PostgreSQL tables and verify database health."""
    db = get_db_manager()
    db.create_tables()
    info = db.health_check()
    console.print(Panel.fit(f"PostgreSQL initialized!\n{json.dumps(info, indent=2)}", title="DB Health"))


@app.command("run")
def run_case(
    objective: str = typer.Argument(..., help="Natural-language Egyptian business establishment objective"),
    user_id: str = typer.Option("cli_user", "--user", "-u"),
    doc: list[str] = typer.Option([], "--doc", "-d", help="Attached file as doc_type:file_path"),
) -> None:
    """Run the multi-agent orchestrator on a business establishment objective."""
    db = get_db_manager()
    db.create_tables()
    orch = MainOrchestratorAgent(db=db)
    uploaded = []
    for item in doc:
        if ":" in item:
            dtype, fpath = item.split(":", 1)
            uploaded.append({"doc_type": dtype.strip(), "file_path": fpath.strip()})
    result = orch.run_case(user_id=user_id, objective=objective, uploaded_files=uploaded)
    console.print(Panel(result["final_response"], title=f"Run {result['run_id']} [{result['status']}]"))
    if result.get("approval_request_id"):
        console.print(
            f"[bold yellow]Approval required:[/bold yellow] Run `egypt-nav approve {result['approval_request_id']} --user {user_id} --decision APPROVED`"
        )


@app.command("approve")
def approve(
    approval_id: str = typer.Argument(...),
    user_id: str = typer.Option("cli_user", "--user", "-u"),
    decision: str = typer.Option("APPROVED", "--decision", "-d"),
    note: str = typer.Option("Reviewed via CLI", "--note", "-n"),
) -> None:
    """Approve or reject a pending Human-in-the-Loop approval request."""
    db = get_db_manager()
    orch = MainOrchestratorAgent(db=db)
    result = orch.decide_approval(
        approval_id=approval_id, user_id=user_id, decision=decision, reviewer_note=note
    )
    console.print(Panel(result["final_response"], title=f"Resumed Run {result['run_id']} [{result['status']}]"))


@app.command("resume")
def resume(
    run_id: str = typer.Argument(...),
    user_id: str = typer.Option("cli_user", "--user", "-u"),
) -> None:
    """Recover an interrupted workflow run from its PostgreSQL checkpoint."""
    db = get_db_manager()
    orch = MainOrchestratorAgent(db=db)
    result = orch.resume_run(run_id=run_id, user_id=user_id)
    console.print(Panel(result["final_response"], title=f"Recovered Run {result['run_id']} [{result['status']}]"))


@app.command("eval-retrieval")
def eval_retrieval() -> None:
    """Evaluate official KB retrieval using Recall@k on 36 curated queries."""
    qpath = get_settings().eval_dir / "retrieval_queries.json"
    queries = json.loads(qpath.read_text(encoding="utf-8"))
    retriever = HybridDocumentRetriever()
    ks = (1, 3, 5, 10)
    sums = {k: 0.0 for k in ks}
    mrr = 0.0
    for q in queries:
        rel = set(q["relevant_doc_ids"])
        hits = retriever.search(q["query"], top_k=10, include_superseded=("141" in q["query"]))
        ranked = [h.document.doc_id for h in hits]
        for idx, did in enumerate(ranked, start=1):
            if did in rel:
                mrr += 1.0 / idx
                break
        for k in ks:
            sums[k] += len(rel & set(ranked[:k])) / max(1, len(rel))
    n = len(queries)
    tbl = Table(title=f"Retrieval Evaluation ({n} Queries)")
    tbl.add_column("Metric")
    tbl.add_column("Score", justify="right")
    for k in ks:
        tbl.add_row(f"Recall@{k}", f"{sums[k] / n:.4f}")
    tbl.add_row("MRR", f"{mrr / n:.4f}")
    console.print(tbl)


@app.command("eval-learning")
def eval_learning() -> None:
    """Run Before (v1) vs After (v2 Reflexion) evaluation on held-out cases."""
    db = get_db_manager()
    db.create_tables()
    engine = ReflexionLearningEngine(db=db)
    rep = engine.run_reflexion_cycle()
    tbl = Table(title="Reflexion Learning Evaluation (Held-Out Test Split)")
    tbl.add_column("Metric")
    tbl.add_column("Before (v1)", justify="right")
    tbl.add_column("After (v2)", justify="right")
    tbl.add_column("Delta", justify="right")
    b, a, d = rep["before_v1_held_out"], rep["after_v2_held_out"], rep["improvement_delta_held_out"]
    tbl.add_row("Precision", f"{b['precision']:.4f}", f"{a['precision']:.4f}", f"{d['precision_delta']:+.4f}")
    tbl.add_row("Recall", f"{b['recall']:.4f}", f"{a['recall']:.4f}", f"{d['recall_delta']:+.4f}")
    tbl.add_row("F1", f"{b['f1']:.4f}", f"{a['f1']:.4f}", f"{d['f1_delta']:+.4f}")
    tbl.add_row("Exact Match", f"{b['exact_match_rate']:.4f}", f"{a['exact_match_rate']:.4f}", f"{d['exact_match_delta']:+.4f}")
    console.print(tbl)


@app.command("serve-api")
def serve_api(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Launch the FastAPI REST server."""
    import uvicorn

    uvicorn.run("egypt_navigator.api.main:app", host=host, port=port, reload=False)


@app.command("serve-ui")
def serve_ui(port: int = 8501) -> None:
    """Launch the Streamlit interactive dashboard."""
    ui_file = Path(__file__).resolve().parent / "ui" / "streamlit_app.py"
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(ui_file), "--server.port", str(port)], check=True)


if __name__ == "__main__":
    app()
