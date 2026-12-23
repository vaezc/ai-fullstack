"""Unified Eval Suite Runner across all 4 pillars of ai-fullstack.

Runs:
  1. RAG Retrieval Eval (Vector-Only vs Lexical BM25 vs Hybrid RRF)
  2. Agent Tool Routing, Payload Sanitization & Generative UI Compiler Eval
  3. Harbor-inspired Sandbox Agent State, Trajectory & RBAC/SoD Eval
  4. Memory Golden Dataset Schema & Scorer Integrity Check (or live LLM eval with --live-memory)

Usage (from apps/api):
  .venv/bin/python -m evals.run_all_evals --save-report evals/eval_summary.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.core.config import get_settings
from evals.run_agent_eval import load_agent_dataset, run_agent_eval
from evals.run_memory_eval import load_dataset as load_memory_dataset
from evals.run_rag_eval import load_rag_dataset, run_rag_eval
from evals.run_sandbox_eval import load_sandbox_dataset, run_sandbox_eval


async def run_all_evals(*, live_sandbox: bool = False, model: str | None = None) -> dict[str, Any]:
    settings = get_settings()

    rag_dataset = load_rag_dataset()
    rag_report = await run_rag_eval(rag_dataset, settings, use_live_embeddings=False)

    agent_dataset = load_agent_dataset()
    agent_report = run_agent_eval(agent_dataset)

    sandbox_dataset = load_sandbox_dataset()
    sandbox_report = await run_sandbox_eval(
        sandbox_dataset,
        mode="live" if live_sandbox else "scripted",
        settings=settings,
        model=model,
    )

    memory_dataset = load_memory_dataset()
    memory_cases = len(memory_dataset.get("extraction_cases", [])) + len(
        memory_dataset.get("reconciliation_cases", [])
    )

    rag_queries = len(rag_dataset.get("queries", []))
    agent_cases = int(agent_report["summary"]["total_cases"])
    sandbox_tasks = int(sandbox_report["summary"]["total_tasks"])
    total_cases = rag_queries + memory_cases + agent_cases + sandbox_tasks

    hybrid_summary = rag_report["summary"]["hybrid"]
    vector_summary = rag_report["summary"]["vector"]

    return {
        "total_cases": total_cases,
        "pillars": {
            "rag_retrieval": {
                "cases": rag_queries,
                "corpus_docs": len(rag_dataset.get("corpus", [])),
                "vector_only_recall_at_3": vector_summary["recall_at_3"],
                "hybrid_recall_at_3": hybrid_summary["recall_at_3"],
                "hybrid_mrr_at_3": hybrid_summary["mrr_at_3"],
                "hybrid_ndcg_at_3": hybrid_summary["ndcg_at_3"],
            },
            "agent_tool_and_ui": {
                "cases": agent_cases,
                "passed": agent_report["summary"]["total_passed"],
                "pass_rate": agent_report["summary"]["overall_pass_rate"],
                "by_category": agent_report["summary"]["by_category"],
            },
            "sandbox_state_trajectory_rbac": {
                "cases": sandbox_tasks,
                "passed": sandbox_report["summary"]["total_passed"],
                "pass_rate": sandbox_report["summary"]["overall_pass_rate"],
                "state_pass_rate": sandbox_report["summary"]["state_pass_rate"],
                "trajectory_pass_rate": sandbox_report["summary"]["trajectory_pass_rate"],
                "security_pass_rate": sandbox_report["summary"]["security_pass_rate"],
                "mode": sandbox_report["summary"]["mode"],
            },
            "memory_golden": {
                "cases": memory_cases,
                "extraction_cases": len(memory_dataset.get("extraction_cases", [])),
                "reconciliation_cases": len(memory_dataset.get("reconciliation_cases", [])),
                "note": "Run `python -m evals.run_memory_eval --mode live` with LLM_API_KEY for live extraction/reconciliation scoring.",
            },
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run all ai-fullstack eval suites.")
    parser.add_argument("--live-sandbox", action="store_true", help="Run sandbox eval against live LLM.")
    parser.add_argument("--model", type=str, default=None, help="Override model for live sandbox eval.")
    parser.add_argument("--save-report", type=Path, default=None)
    args = parser.parse_args()

    summary = asyncio.run(run_all_evals(live_sandbox=args.live_sandbox, model=args.model))
    p = summary["pillars"]

    print(f"\n=== ai-fullstack Unified Eval Suite (Total: {summary['total_cases']} cases) ===")
    print(
        f"1. RAG Hybrid Retrieval ({p['rag_retrieval']['cases']} queries / {p['rag_retrieval']['corpus_docs']} docs): "
        f"Vector Recall@3={p['rag_retrieval']['vector_only_recall_at_3']*100:.1f}% -> "
        f"Hybrid Recall@3={p['rag_retrieval']['hybrid_recall_at_3']*100:.1f}%, "
        f"MRR@3={p['rag_retrieval']['hybrid_mrr_at_3']*100:.1f}%"
    )
    print(
        f"2. Agent Tool & UI Compiler ({p['agent_tool_and_ui']['cases']} cases): "
        f"{p['agent_tool_and_ui']['passed']}/{p['agent_tool_and_ui']['cases']} "
        f"({p['agent_tool_and_ui']['pass_rate']*100:.1f}%)"
    )
    print(
        f"3. Sandbox State / Trajectory / RBAC ({p['sandbox_state_trajectory_rbac']['cases']} tasks, "
        f"mode={p['sandbox_state_trajectory_rbac']['mode']}): "
        f"{p['sandbox_state_trajectory_rbac']['passed']}/{p['sandbox_state_trajectory_rbac']['cases']} "
        f"({p['sandbox_state_trajectory_rbac']['pass_rate']*100:.1f}%)"
    )
    print(
        f"4. Memory Golden Dataset ({p['memory_golden']['cases']} cases: "
        f"{p['memory_golden']['extraction_cases']} extraction + {p['memory_golden']['reconciliation_cases']} reconciliation)"
    )

    if args.save_report:
        args.save_report.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved unified summary to {args.save_report}")

    all_ok = (
        p["agent_tool_and_ui"]["pass_rate"] == 1.0
        and p["sandbox_state_trajectory_rbac"]["pass_rate"] == 1.0
        and p["rag_retrieval"]["hybrid_recall_at_3"] >= p["rag_retrieval"]["vector_only_recall_at_3"]
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
