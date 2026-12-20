"""Deterministic Agent Tool Routing & Generative UI Compiler Eval runner.

Completes the 3-pillar Eval Suite alongside run_memory_eval.py and run_rag_eval.py.

Usage (from apps/api):
  .venv/bin/python -m evals.run_agent_eval --save-report evals/agent_baseline.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.services.agent import build_tool_proposal_from_calls, detect_hitl_tool_proposal
from app.services.ui_compiler import StreamingUiCompiler

DEFAULT_AGENT_DATASET_PATH = Path(__file__).resolve().parent / "agent_trajectory_golden.json"


@dataclass(slots=True)
class AgentEvalCaseResult:
    case_id: str
    category: str
    passed: bool
    reason: str


def load_agent_dataset(path: Path = DEFAULT_AGENT_DATASET_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_agent_eval(dataset: dict[str, Any]) -> dict[str, Any]:
    results: list[AgentEvalCaseResult] = []

    # 1. Tool routing accuracy
    for case in dataset.get("tool_routing_cases", []):
        proposal = detect_hitl_tool_proposal(case["prompt"])
        expected_tool = case["expected_tool"]
        if expected_tool is None:
            passed = proposal is None
            reason = "正确识别为普通问答" if passed else f"误触发工具：{proposal.tool_name}"
        elif proposal is None:
            passed = False
            reason = f"漏触发：期望 {expected_tool}"
        elif proposal.tool_name != expected_tool:
            passed = False
            reason = f"路由错误：期望 {expected_tool}，实际 {proposal.tool_name}"
        elif case.get("expected_category") and proposal.tool_args.get("category") != case["expected_category"]:
            passed = False
            reason = f"分类错误：期望 {case['expected_category']}，实际 {proposal.tool_args.get('category')}"
        elif case.get("expected_priority") and proposal.tool_args.get("priority") != case["expected_priority"]:
            passed = False
            reason = f"优先级错误：期望 {case['expected_priority']}，实际 {proposal.tool_args.get('priority')}"
        else:
            passed = True
            reason = "工具路由与槽位抽取准确"
        results.append(AgentEvalCaseResult(case["id"], "tool_routing", passed, reason))

    # 2. Tool payload merging & sanitization
    for case in dataset.get("tool_payload_cases", []):
        calls = [(c["name"], json.dumps(c["args"], ensure_ascii=False)) for c in case["calls"]]
        proposal = build_tool_proposal_from_calls(calls)
        if proposal is None or proposal.tool_name != case["expected_tool"]:
            results.append(
                AgentEvalCaseResult(case["id"], "tool_payload", False, "工具载荷构建失败")
            )
            continue
        serialized = json.dumps(proposal.tool_args, ensure_ascii=False)
        missing = [s for s in case.get("must_contain", []) if s not in serialized]
        forbidden = [s for s in case.get("must_not_contain", []) if s in serialized]
        if missing or forbidden:
            results.append(
                AgentEvalCaseResult(
                    case["id"],
                    "tool_payload",
                    False,
                    f"载荷校验失败 missing={missing} forbidden={forbidden}",
                )
            )
        else:
            results.append(AgentEvalCaseResult(case["id"], "tool_payload", True, "载荷合并与清洗通过"))

    # 3. Streaming Generative UI Compiler (auto-closing, whitelist, XSS safety)
    for case in dataset.get("ui_compiler_cases", []):
        compiler = StreamingUiCompiler()
        raw_stream = case["stream"]
        chunk_size = int(case.get("chunk_size", 24))
        streaming_patch_count = 0
        for idx in range(0, len(raw_stream), chunk_size):
            _, patches = compiler.feed(raw_stream[idx : idx + chunk_size])
            streaming_patch_count += sum(1 for p in patches if p.status == "streaming")
        compiler.finalize()

        widgets = compiler.widgets
        expected_type = case["expect_widget_type"]
        if expected_type is None:
            passed = len(widgets) == 0
            reason = "非白名单组件已安全拦截并降级" if passed else f"安全越权：意外渲染了 {widgets}"
        elif not widgets or widgets[0].get("type") != expected_type:
            passed = False
            reason = f"组件编译失败：期望 {expected_type}"
        elif case.get("expect_streaming_patches") and streaming_patch_count == 0:
            passed = False
            reason = "未在流式期间触发局部 JSON 自动闭合补丁"
        elif case.get("forbid_in_widget") and case["forbid_in_widget"] in json.dumps(widgets, ensure_ascii=False).lower():
            passed = False
            reason = f"XSS 过滤失败：仍包含 {case['forbid_in_widget']}"
        else:
            passed = True
            reason = f"流式编译与安全校验通过（streaming_patches={streaming_patch_count}）"
        results.append(AgentEvalCaseResult(case["id"], "ui_compiler", passed, reason))

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    by_category: dict[str, float] = {}
    for cat in ("tool_routing", "tool_payload", "ui_compiler"):
        cat_items = [r for r in results if r.category == cat]
        by_category[cat] = round(
            sum(1 for r in cat_items if r.passed) / max(1, len(cat_items)), 4
        )

    return {
        "summary": {
            "total_cases": total,
            "total_passed": passed_count,
            "overall_pass_rate": round(passed_count / max(1, total), 4),
            "by_category": by_category,
        },
        "results": [asdict(r) for r in results],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Agent Tool Routing & Generative UI Eval.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_AGENT_DATASET_PATH)
    parser.add_argument("--save-report", type=Path, default=None)
    args = parser.parse_args()

    dataset = load_agent_dataset(args.dataset)
    report = run_agent_eval(dataset)
    s = report["summary"]
    print(f"\n=== Agent Tool & Generative UI Eval ===")
    print(f"Overall Pass Rate : {s['overall_pass_rate'] * 100:.1f}% ({s['total_passed']}/{s['total_cases']})")
    for cat, rate in s["by_category"].items():
        print(f"  {cat:<14}: {rate * 100:.1f}%")

    if args.save_report:
        args.save_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved report to {args.save_report}")

    return 0 if s["total_passed"] == s["total_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
