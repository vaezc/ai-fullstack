"""Lightweight Agent Eval runner for long-term memory extraction and reconciliation.

Usage (from repo root):
  apps/api/.venv/bin/python -m evals.run_memory_eval --mode live
  apps/api/.venv/bin/python -m evals.run_memory_eval --mode live --save-report apps/api/evals/last_report.json
  apps/api/.venv/bin/python -m evals.run_memory_eval --mode live --baseline apps/api/evals/last_report.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Ensure apps/api is importable when executed directly as a script.
_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.core.config import Settings, get_settings
from app.services.agent import RetrievedMemory
from app.services.llm import resolve_provider
from app.services.memory_writer import (
    ExtractedFact,
    MemoryDecision,
    extract_candidate_facts,
    reconcile_fact_with_existing,
)

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "memory_golden.json"


@dataclass(slots=True)
class CaseResult:
    case_id: str
    stage: str
    passed: bool
    latency_ms: float
    reason: str
    observed: Any
    expected: Any


def load_dataset(path: Path = DEFAULT_DATASET_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_extraction_case(
    case: dict[str, Any],
    facts: list[ExtractedFact],
    latency_ms: float = 0.0,
) -> CaseResult:
    expect_extract = bool(case["expect_extract"])
    min_facts = int(case.get("min_facts", 1 if expect_extract else 0))
    expected_keywords: list[str] = list(case.get("expected_keywords") or [])
    expected_categories: list[str] = list(case.get("expected_categories") or [])

    observed_payload = [{"category": f.category, "content": f.content} for f in facts]
    expected_payload = {
        "expect_extract": expect_extract,
        "min_facts": min_facts,
        "expected_categories": expected_categories,
        "expected_keywords": expected_keywords,
    }

    if not expect_extract:
        passed = len(facts) == 0
        reason = "正确忽略非记忆对话" if passed else f"误报：不应抽取，但抽出了 {len(facts)} 条"
        return CaseResult(
            case_id=case["id"],
            stage="extraction",
            passed=passed,
            latency_ms=round(latency_ms, 1),
            reason=reason,
            observed=observed_payload,
            expected=expected_payload,
        )

    if len(facts) < min_facts:
        return CaseResult(
            case_id=case["id"],
            stage="extraction",
            passed=False,
            latency_ms=round(latency_ms, 1),
            reason=f"漏抽：期望至少 {min_facts} 条原子事实，实际仅 {len(facts)} 条",
            observed=observed_payload,
            expected=expected_payload,
        )

    combined_text = " ".join(f.content for f in facts).lower()
    missing_kw = [kw for kw in expected_keywords if kw.lower() not in combined_text]
    if missing_kw:
        return CaseResult(
            case_id=case["id"],
            stage="extraction",
            passed=False,
            latency_ms=round(latency_ms, 1),
            reason=f"缺少关键词：{missing_kw}",
            observed=observed_payload,
            expected=expected_payload,
        )

    if expected_categories:
        observed_cats = {f.category for f in facts}
        if not (observed_cats & set(expected_categories)):
            return CaseResult(
                case_id=case["id"],
                stage="extraction",
                passed=False,
                latency_ms=round(latency_ms, 1),
                reason=f"分类偏差：期望命中 {expected_categories}，实际为 {sorted(observed_cats)}",
                observed=observed_payload,
                expected=expected_payload,
            )

    return CaseResult(
        case_id=case["id"],
        stage="extraction",
        passed=True,
        latency_ms=round(latency_ms, 1),
        reason="抽取准确",
        observed=observed_payload,
        expected=expected_payload,
    )


def evaluate_reconciliation_case(
    case: dict[str, Any],
    decision: MemoryDecision,
    latency_ms: float = 0.0,
) -> CaseResult:
    expected_action = case["expected_action"]
    expected_target_id = case.get("expected_target_id")
    expected_keywords: list[str] = list(case.get("expected_keywords") or [])

    observed_payload = decision.model_dump()
    expected_payload = {
        "expected_action": expected_action,
        "expected_target_id": expected_target_id,
        "expected_keywords": expected_keywords,
    }

    if decision.action != expected_action:
        return CaseResult(
            case_id=case["id"],
            stage="reconciliation",
            passed=False,
            latency_ms=round(latency_ms, 1),
            reason=f"动作错误：期望 {expected_action}，实际 {decision.action}",
            observed=observed_payload,
            expected=expected_payload,
        )

    if expected_target_id is not None and decision.memory_id != expected_target_id:
        return CaseResult(
            case_id=case["id"],
            stage="reconciliation",
            passed=False,
            latency_ms=round(latency_ms, 1),
            reason=f"目标 ID 错误：期望 {expected_target_id}，实际 {decision.memory_id}",
            observed=observed_payload,
            expected=expected_payload,
        )

    if expected_keywords:
        content_lower = (decision.content or "").lower()
        missing_kw = [kw for kw in expected_keywords if kw.lower() not in content_lower]
        if missing_kw:
            return CaseResult(
                case_id=case["id"],
                stage="reconciliation",
                passed=False,
                latency_ms=round(latency_ms, 1),
                reason=f"合并后内容缺少关键词：{missing_kw}",
                observed=observed_payload,
                expected=expected_payload,
            )

    return CaseResult(
        case_id=case["id"],
        stage="reconciliation",
        passed=True,
        latency_ms=round(latency_ms, 1),
        reason="裁决准确",
        observed=observed_payload,
        expected=expected_payload,
    )


def compute_summary(
    extraction_results: list[CaseResult],
    reconciliation_results: list[CaseResult],
) -> dict[str, Any]:
    pos_cases = [r for r in extraction_results if r.expected["expect_extract"]]
    neg_cases = [r for r in extraction_results if not r.expected["expect_extract"]]

    pos_passed = sum(1 for r in pos_cases if r.passed)
    neg_failed = sum(1 for r in neg_cases if not r.passed)

    rec_passed = sum(1 for r in reconciliation_results if r.passed)
    target_id_cases = [r for r in reconciliation_results if r.expected["expected_target_id"] is not None]
    target_id_hits = sum(
        1
        for r in target_id_cases
        if isinstance(r.observed, dict) and r.observed.get("memory_id") == r.expected["expected_target_id"]
    )

    all_results = extraction_results + reconciliation_results
    total_passed = sum(1 for r in all_results if r.passed)
    avg_latency = (
        round(sum(r.latency_ms for r in all_results) / len(all_results), 1)
        if all_results
        else 0.0
    )

    return {
        "total_cases": len(all_results),
        "total_passed": total_passed,
        "overall_pass_rate": round(total_passed / len(all_results), 4) if all_results else 0.0,
        "extraction_recall": round(pos_passed / len(pos_cases), 4) if pos_cases else 1.0,
        "extraction_false_positive_rate": round(neg_failed / len(neg_cases), 4) if neg_cases else 0.0,
        "reconciliation_action_accuracy": (
            round(rec_passed / len(reconciliation_results), 4) if reconciliation_results else 1.0
        ),
        "reconciliation_target_id_accuracy": (
            round(target_id_hits / len(target_id_cases), 4) if target_id_cases else 1.0
        ),
        "avg_latency_ms": avg_latency,
    }


def compare_with_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
) -> tuple[dict[str, float], bool]:
    """Compare key metrics against a baseline report; returns (deltas, has_regression)."""
    higher_is_better = [
        "overall_pass_rate",
        "extraction_recall",
        "reconciliation_action_accuracy",
        "reconciliation_target_id_accuracy",
    ]
    lower_is_better = ["extraction_false_positive_rate"]

    deltas: dict[str, float] = {}
    has_regression = False

    for metric in higher_is_better:
        diff = round(float(current.get(metric, 0.0)) - float(baseline.get(metric, 0.0)), 4)
        deltas[metric] = diff
        if diff < 0:
            has_regression = True

    for metric in lower_is_better:
        diff = round(float(current.get(metric, 0.0)) - float(baseline.get(metric, 0.0)), 4)
        deltas[metric] = diff
        if diff > 0:
            has_regression = True

    return deltas, has_regression


async def run_live_eval(
    dataset: dict[str, Any],
    settings: Settings,
    model: str,
) -> tuple[list[CaseResult], list[CaseResult]]:
    extraction_results: list[CaseResult] = []
    for case in dataset.get("extraction_cases", []):
        started = time.perf_counter()
        facts = await extract_candidate_facts(
            user_prompt=case["user_prompt"],
            assistant_reply=case["assistant_reply"],
            model=model,
            settings=settings,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        extraction_results.append(evaluate_extraction_case(case, facts, elapsed_ms))

    reconciliation_results: list[CaseResult] = []
    for case in dataset.get("reconciliation_cases", []):
        candidate = ExtractedFact.model_validate(case["candidate"])
        existing = [
            RetrievedMemory(
                id=uuid.UUID(item["id"]),
                category=item["category"],
                content=item["content"],
                score=float(item["score"]),
            )
            for item in case.get("existing", [])
        ]
        started = time.perf_counter()
        decision = await reconcile_fact_with_existing(
            fact=candidate,
            existing=existing,
            model=model,
            settings=settings,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        reconciliation_results.append(evaluate_reconciliation_case(case, decision, elapsed_ms))

    return extraction_results, reconciliation_results


def _print_report(
    model: str,
    summary: dict[str, Any],
    results: list[CaseResult],
    deltas: dict[str, float] | None = None,
) -> None:
    print(f"\n=== Memory Eval Report (model={model}) ===")
    print(
        f"Overall Pass Rate : {summary['overall_pass_rate'] * 100:.1f}% "
        f"({summary['total_passed']}/{summary['total_cases']})"
    )
    print(f"Extraction Recall : {summary['extraction_recall'] * 100:.1f}%")
    print(f"Extraction FPR    : {summary['extraction_false_positive_rate'] * 100:.1f}% (lower is better)")
    print(f"Reconcile Acc     : {summary['reconciliation_action_accuracy'] * 100:.1f}%")
    print(f"Target ID Acc     : {summary['reconciliation_target_id_accuracy'] * 100:.1f}%")
    print(f"Avg Latency       : {summary['avg_latency_ms']:.1f} ms")

    if deltas is not None:
        print("\n--- Baseline Comparison ---")
        for metric, diff in deltas.items():
            sign = "+" if diff > 0 else ""
            print(f"  {metric}: {sign}{diff * 100:.1f}pp")

    failures = [r for r in results if not r.passed]
    if failures:
        print(f"\n--- Failed Cases ({len(failures)}) ---")
        for item in failures:
            print(f"  [FAIL] {item.case_id} ({item.stage}): {item.reason}")
            print(f"         observed={json.dumps(item.observed, ensure_ascii=False)}")
    else:
        print("\nAll golden cases passed.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Memory Eval against golden dataset.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--model", type=str, default="")
    parser.add_argument("--save-report", type=Path, default=None)
    parser.add_argument("--baseline", type=Path, default=None)
    args = parser.parse_args()

    settings = get_settings()
    if resolve_provider(settings) == "mock":
        print("LLM_API_KEY is not configured; live eval requires a real OpenAI-compatible model.")
        return 2

    model = args.model.strip() or settings.llm_model
    dataset = load_dataset(args.dataset)
    ext_results, rec_results = asyncio.run(run_live_eval(dataset, settings, model))
    summary = compute_summary(ext_results, rec_results)

    deltas: dict[str, float] | None = None
    has_regression = False
    if args.baseline and args.baseline.exists():
        baseline_data = json.loads(args.baseline.read_text(encoding="utf-8"))
        deltas, has_regression = compare_with_baseline(summary, baseline_data.get("summary", {}))

    all_results = ext_results + rec_results
    _print_report(model, summary, all_results, deltas)

    if args.save_report:
        report_payload = {
            "model": model,
            "summary": summary,
            "results": [asdict(item) for item in all_results],
        }
        args.save_report.write_text(
            json.dumps(report_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved report to {args.save_report}")

    return 1 if has_regression else 0


if __name__ == "__main__":
    raise SystemExit(main())
