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
from app.services.context_budget import assemble_budgeted_context
from app.services.document_parser import ParsedBlock, ParsedDocument
from app.services.document_slicing import slice_parsed_document
from app.services.skills import select_dynamic_skills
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

    # 4. Progressive Document Slicing & Prefix-Cache-Safe On-Demand Skills
    for case in dataset.get("doc_slicing_and_skill_cases", []):
        if "expected_skill" in case:
            selected = select_dynamic_skills(
                case["query"],
                has_rag_chunks=bool(case.get("has_rag_chunks", False)),
            )
            names = [s.name for s in selected]
            base_msgs, _, _, base_report = assemble_budgeted_context(
                system_prompt="You are an enterprise assistant.",
                memories=[],
                rag_chunks=[],
                history_messages=[
                    {"role": "user", "content": "历史问题"},
                    {"role": "assistant", "content": "历史回答"},
                    {"role": "user", "content": case["query"]},
                ],
                max_context_tokens=4000,
                dynamic_skills=[],
            )
            skill_msgs, _, _, skill_report = assemble_budgeted_context(
                system_prompt="You are an enterprise assistant.",
                memories=[],
                rag_chunks=[],
                history_messages=[
                    {"role": "user", "content": "历史问题"},
                    {"role": "assistant", "content": "历史回答"},
                    {"role": "user", "content": case["query"]},
                ],
                max_context_tokens=4000,
                dynamic_skills=selected,
            )
            prefix_intact = (
                base_msgs[:3] == skill_msgs[:3]
                and base_report.static_prefix_tokens == skill_report.static_prefix_tokens
            )
            passed = case["expected_skill"] in names and prefix_intact
            reason = (
                f"按需命中 {names} 且静态前缀 100% 保持一致（skill_tokens={skill_report.skill_tokens}）"
                if passed
                else f"Skill 命中或前缀校验失败：selected={names}, prefix_intact={prefix_intact}"
            )
            results.append(AgentEvalCaseResult(case["id"], "doc_slicing_and_skills", passed, reason))
            continue

        total_pages = int(case.get("total_pages", 20))
        blocks = []
        for page in range(1, total_pages + 1):
            blocks.append(
                ParsedBlock(
                    page_number=page,
                    block_type="text",
                    content=f"第 {page} 页制度正文。" + ("条款说明与合规要求细节。" * 50),
                )
            )
            if page in {14, 15}:
                blocks.append(
                    ParsedBlock(
                        page_number=page,
                        block_type="table",
                        content=f"| 级别 | 第{page}页标准 |\n| 一线 | 650元/晚 |",
                    )
                )
        parsed = ParsedDocument(parser="mineru", page_count=total_pages, blocks=blocks)
        sliced = slice_parsed_document(
            parsed,
            document_id="eval-doc-001",
            filename="handbook.pdf",
            mode=str(case.get("mode", "full")),
            start_page=case.get("start_page"),
            end_page=case.get("end_page"),
            block_types=case.get("block_types"),
        )
        min_savings = float(case.get("min_token_savings_pct", 50.0))
        actual_savings = float(sliced["token_savings_pct"])
        passed = actual_savings >= min_savings
        reason = (
            f"mode={sliced['mode']} 节省 {actual_savings}% token（{sliced['returned_tokens']}/{sliced['full_document_tokens']}）"
            if passed
            else f"token 节省不足：期望 >= {min_savings}%，实际 {actual_savings}%"
        )
        results.append(AgentEvalCaseResult(case["id"], "doc_slicing_and_skills", passed, reason))

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    by_category: dict[str, float] = {}
    for cat in ("tool_routing", "tool_payload", "ui_compiler", "doc_slicing_and_skills"):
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
