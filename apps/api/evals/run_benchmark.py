"""Reproducible End-to-End Latency & Token Cost Benchmark Suite for ai-fullstack.

Measures real local service-layer latency (P50 / P95 / P99 & QPS) across:
  1. Hybrid RAG Retrieval (BM25 + RRF fusion at 14 / 100 / 500 chunk scales)
  2. Streaming Generative UI Compiler (incremental partial-JSON repair + XSS guard)
  3. Sandbox Agent Pipeline (ReAct + HITL interrupt/resume + RBAC/SoD verification)
  4. Prompt Token Budget & Cost Model across Pure Chat / RAG+Memory / ReAct+HITL profiles
  5. Optional --live upstream LLM TTFT, Total Latency, and real API Token usage

Usage (from apps/api):
  .venv/bin/python -m evals.run_benchmark --save-json evals/benchmark_report.json --write-markdown ../../docs/benchmarks.md
  .venv/bin/python -m evals.run_benchmark --live --model deepseek-chat
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.core.config import Settings, get_settings
from app.services.agent import AGENT_TOOLS_SCHEMA
from app.services.llm import (
    estimate_messages_tokens,
    estimate_tokens,
    resolve_provider,
    stream_chat_completion,
)
from app.services.rag import RetrievedChunk, fuse_rrf, score_lexical_bm25
from app.services.ui_compiler import StreamingUiCompiler
from evals.run_rag_eval import load_rag_dataset
from evals.run_sandbox_eval import load_sandbox_dataset, run_single_sandbox_task


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _summarize_latencies(samples_ms: list[float]) -> dict[str, float]:
    total_sec = sum(samples_ms) / 1000.0
    qps = round(len(samples_ms) / total_sec, 1) if total_sec > 0 else 0.0
    return {
        "iterations": len(samples_ms),
        "p50_ms": _percentile(samples_ms, 50),
        "p95_ms": _percentile(samples_ms, 95),
        "p99_ms": _percentile(samples_ms, 99),
        "qps": qps,
    }


def bench_hybrid_rag(scales: tuple[int, ...] = (14, 100, 500), iterations: int = 80) -> list[dict[str, Any]]:
    dataset = load_rag_dataset()
    base_corpus = dataset["corpus"]
    queries = [q["query"] for q in dataset["queries"]]
    results: list[dict[str, Any]] = []

    for scale in scales:
        chunks: list[RetrievedChunk] = []
        for idx in range(scale):
            src = base_corpus[idx % len(base_corpus)]
            chunks.append(
                RetrievedChunk(
                    chunk_id=uuid.uuid4(),
                    document_id=uuid.uuid4(),
                    filename=f"{src['filename']}#{idx}",
                    chunk_index=idx,
                    content=src["content"],
                    score=round(max(0.05, 0.95 - (idx % 20) * 0.04), 4),
                )
            )

        samples: list[float] = []
        for i in range(iterations):
            q = queries[i % len(queries)]
            t0 = time.perf_counter()
            lex_hits = score_lexical_bm25(q, chunks)
            fuse_rrf(chunks[:20], lex_hits[:20], rrf_k=60, top_k=5)
            samples.append((time.perf_counter() - t0) * 1000.0)

        results.append({"corpus_chunks": scale, **_summarize_latencies(samples)})
    return results


def bench_ui_compiler(iterations: int = 200) -> dict[str, Any]:
    sample_stream = (
        "以下是为你整理的差旅住宿额度试算：\n"
        "```ui-widget\n"
        '{"type":"calculator","title":"差旅住宿试算","currency":"元","fields":['
        '{"id":"days","label":"出差天数","kind":"slider","min":1,"max":14,"step":1,"default":4,"unit":"晚"},'
        '{"id":"rate","label":"城市级别","kind":"select","default":650,"options":[{"label":"一线城市","value":650},{"label":"二线城市","value":480}]}'
        '],"formula":{"label":"报销上限","qty_field":"days","rate_field":"rate","extra_per_unit":120}}\n'
        "```\n"
        "如需超标住宿请提交行政特批工单。"
    )
    samples: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        compiler = StreamingUiCompiler()
        for idx in range(0, len(sample_stream), 20):
            compiler.feed(sample_stream[idx : idx + 20])
        compiler.finalize()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {"stream_chars": len(sample_stream), "chunk_size": 20, **_summarize_latencies(samples)}


async def bench_sandbox_pipeline(rounds: int = 5) -> dict[str, Any]:
    dataset = load_sandbox_dataset()
    tasks = dataset["tasks"]
    samples: list[float] = []
    for _ in range(rounds):
        for task in tasks:
            t0 = time.perf_counter()
            res = await run_single_sandbox_task(task, mode="scripted")
            if not res.passed:
                raise RuntimeError(f"Benchmark task failed: {task['id']}: {res.failures}")
            samples.append((time.perf_counter() - t0) * 1000.0)
    return {"task_count": len(tasks), "rounds": rounds, **_summarize_latencies(samples)}


def measure_token_cost_profiles() -> list[dict[str, Any]]:
    """Measure deterministic prompt/completion token budgets across 3 real conversation profiles."""
    rag_context = (
        "[1] travel-policy.md: 一线城市（北上广深）出差住宿报销上限为 650 元/晚，餐补 120 元/天，需在 15 个工作日内提交电子行程单。\n"
        "[2] vpn-errors.md: 客户端报错 ERR-VPN-403 表示账号未绑定研发安全组或连续 90 天未登录被冻结，需提交 IT 支持工单解封。\n"
        "[3] hr-leave.md: 正式员工入职满一年享 5 天带薪年假，请假 3 天以内由直属审批人审核。"
    )
    memory_context = (
        "- (preference) 回复优先先给结论和代码，不要铺垫太长。\n"
        "- (profile) 主力技术栈为 FastAPI + TypeScript + PostgreSQL/pgvector。"
    )
    tools_tokens = estimate_tokens(json.dumps(AGENT_TOOLS_SCHEMA, ensure_ascii=False))

    profiles = [
        {
            "profile": "纯对话问答（无 RAG / 无工具）",
            "messages": [
                {"role": "system", "content": "你是企业内部 AI 助手，请准确、简洁地回答用户问题。"},
                {"role": "user", "content": "FastAPI 里的 Depends 和普通装饰器有什么区别？"},
            ],
            "include_tools": False,
            "typical_completion_tokens": 220,
        },
        {
            "profile": "知识库混合检索（RAG Top-3 + 长期记忆）",
            "messages": [
                {
                    "role": "system",
                    "content": f"你是企业内部 AI 助手。\n\n[长期记忆]\n{memory_context}\n\n[知识库检索]\n{rag_context}",
                },
                {"role": "user", "content": "去上海出差 4 晚住宿和餐补预算一共多少？超标怎么处理？"},
            ],
            "include_tools": False,
            "typical_completion_tokens": 280,
        },
        {
            "profile": "ReAct 多步工具 + HITL 工单草拟（含 6 工具 Schema）",
            "messages": [
                {
                    "role": "system",
                    "content": f"你是企业内部 AI 服务台助手。\n\n[长期记忆]\n{memory_context}\n\n[知识库检索]\n{rag_context}",
                },
                {"role": "user", "content": "先查差旅标准，然后帮我提一个行政工单：上海出差 4 晚超标住宿特批"},
                {
                    "role": "assistant",
                    "content": "我先为你核对一线城市差旅标准，再草拟行政特批工单。",
                },
                {
                    "role": "tool",
                    "content": json.dumps({"hits": [rag_context[:120]]}, ensure_ascii=False),
                },
            ],
            "include_tools": True,
            "typical_completion_tokens": 340,
        },
    ]

    # Reference pricing (DeepSeek-V3 / OpenAI-compatible typical cache-miss rate: ¥2/1M input, ¥8/1M output)
    in_price_per_m_cny = 2.0
    out_price_per_m_cny = 8.0

    rows: list[dict[str, Any]] = []
    for item in profiles:
        prompt_tok = estimate_messages_tokens(item["messages"]) + (tools_tokens if item["include_tools"] else 0)
        comp_tok = int(item["typical_completion_tokens"])
        cost_per_1k_cny = round(
            (prompt_tok * in_price_per_m_cny + comp_tok * out_price_per_m_cny) / 1000.0,
            4,
        )
        rows.append(
            {
                "profile": item["profile"],
                "prompt_tokens": prompt_tok,
                "completion_tokens": comp_tok,
                "total_tokens": prompt_tok + comp_tok,
                "est_cost_per_1k_turns_cny": cost_per_1k_cny,
            }
        )
    return rows


async def bench_live_llm(settings: Settings, model: str, runs: int = 3) -> dict[str, Any]:
    if resolve_provider(settings) == "mock":
        raise RuntimeError("未配置 LLM_API_KEY，无法执行 --live 线上模型延迟与成本实测。")

    prompts = [
        "一句话说明 FastAPI Depends 的核心优势。",
        "一线城市出差住宿标准 650 元/晚，4 晚总计多少元？直接给数字。",
        "用两句话解释为什么混合检索（Vector + BM25 RRF）能提升错误码召回率。",
    ]
    ttft_samples: list[float] = []
    total_samples: list[float] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0

    for i in range(runs):
        t0 = time.perf_counter()
        first_token_ms: float | None = None
        async for chunk in stream_chat_completion(
            messages=[
                {"role": "system", "content": "请简洁回答。"},
                {"role": "user", "content": prompts[i % len(prompts)]},
            ],
            model=model,
            settings=settings,
        ):
            if chunk.delta and first_token_ms is None:
                first_token_ms = (time.perf_counter() - t0) * 1000.0
            if chunk.usage:
                total_prompt_tokens += chunk.usage.prompt_tokens
                total_completion_tokens += chunk.usage.completion_tokens
        total_ms = (time.perf_counter() - t0) * 1000.0
        if first_token_ms is not None:
            ttft_samples.append(first_token_ms)
        total_samples.append(total_ms)

    return {
        "model": model,
        "runs": runs,
        "ttft_p50_ms": _percentile(ttft_samples, 50),
        "ttft_p95_ms": _percentile(ttft_samples, 95),
        "total_p50_ms": _percentile(total_samples, 50),
        "total_p95_ms": _percentile(total_samples, 95),
        "avg_prompt_tokens": round(total_prompt_tokens / max(1, runs), 1),
        "avg_completion_tokens": round(total_completion_tokens / max(1, runs), 1),
    }


def render_markdown(report: dict[str, Any]) -> str:
    env = report["environment"]
    lines = [
        "# 端到端延迟与成本压测报告（Benchmarks）",
        "",
        f"> 生成时间：`{report['generated_at']}` | 运行环境：`Python {env['python']}` on `{env['platform']}`  ",
        "> 复现命令：`cd apps/api && .venv/bin/python -m evals.run_benchmark --save-json evals/benchmark_report.json --write-markdown ../../docs/benchmarks.md`",
        "",
        "---",
        "",
        "## 1. 服务层延迟压测（本地实测）",
        "",
        "### 1.1 Hybrid RAG 混合检索（BM25 词法打分 + RRF 融合）",
        "",
        "| 语料切片规模 | 迭代次数 | P50 (ms) | P95 (ms) | P99 (ms) | 吞吐 (QPS) |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report["hybrid_rag"]:
        lines.append(
            f"| {row['corpus_chunks']} chunks | {row['iterations']} | "
            f"{row['p50_ms']:.3f} | {row['p95_ms']:.3f} | {row['p99_ms']:.3f} | {row['qps']} |"
        )

    ui = report["ui_compiler"]
    sbx = report["sandbox_pipeline"]
    lines.extend(
        [
            "",
            "### 1.2 流式 Generative UI 编译器与 Agent 沙箱状态机",
            "",
            "| 压测链路 | 样本量 | P50 (ms) | P95 (ms) | P99 (ms) | 吞吐 (ops/s) |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
            f"| `StreamingUiCompiler`（{ui['stream_chars']} 字符分片解析 + JSON 自动闭合 + XSS 过滤） | {ui['iterations']} | "
            f"{ui['p50_ms']:.3f} | {ui['p95_ms']:.3f} | {ui['p99_ms']:.3f} | {ui['qps']} |",
            f"| Sandbox Agent 全链路（ReAct + HITL 审批/拒绝 + RBAC/SoD 校验，{sbx['task_count']} 场景） | {sbx['iterations']} | "
            f"{sbx['p50_ms']:.3f} | {sbx['p95_ms']:.3f} | {sbx['p99_ms']:.3f} | {sbx['qps']} |",
            "",
            "---",
            "",
            "## 2. Token 开销与千次对话成本模型",
            "",
            "> Prompt Token 由代码内 `estimate_messages_tokens` 按真实 System Prompt、RAG Top-3 片段与 6 个工具 Schema 实测计算；单价按常见高性价比模型缓存未命中价（输入 `¥2 / 1M tokens`、输出 `¥8 / 1M tokens`）折算，启用前缀缓存命中后输入成本可进一步下降。",
            "",
            "| 业务场景 | 实测 Prompt Tokens | 典型输出 Tokens | 单轮总 Tokens | 千次对话估算成本（RMB） |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report["token_cost_profiles"]:
        lines.append(
            f"| {row['profile']} | {row['prompt_tokens']} | {row['completion_tokens']} | "
            f"{row['total_tokens']} | ¥{row['est_cost_per_1k_turns_cny']:.4f} |"
        )

    lines.extend(["", "---", "", "## 3. 线上大模型端到端 TTFT 与总耗时（`--live`）", ""])
    live = report.get("live_llm")
    if live:
        lines.extend(
            [
                "| 模型 | 实测轮数 | TTFT P50 (ms) | TTFT P95 (ms) | 总耗时 P50 (ms) | 总耗时 P95 (ms) | 平均 Input / Output Tokens |",
                "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
                f"| `{live['model']}` | {live['runs']} | {live['ttft_p50_ms']:.1f} | {live['ttft_p95_ms']:.1f} | "
                f"{live['total_p50_ms']:.1f} | {live['total_p95_ms']:.1f} | "
                f"{live['avg_prompt_tokens']} / {live['avg_completion_tokens']} |",
            ]
        )
    else:
        lines.extend(
            [
                "本次生成运行于离线环境（未启用 `--live`），因此**未填入未经实测的线上模型 TTFT 数据**。",
                "",
                "在配置好 `.env` 中的 `LLM_API_KEY` 后，运行以下命令即可采集真实上游 TTFT、总耗时与 Token 并自动回填本表：",
                "",
                "```bash",
                "cd apps/api",
                ".venv/bin/python -m evals.run_benchmark --live --save-json evals/benchmark_report.json --write-markdown ../../docs/benchmarks.md",
                "```",
            ]
        )
    lines.append("")
    return "\n".join(lines)


async def run_all_benchmarks(*, live: bool = False, model: str | None = None) -> dict[str, Any]:
    settings = get_settings()
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.machine()}",
        },
        "hybrid_rag": bench_hybrid_rag(),
        "ui_compiler": bench_ui_compiler(),
        "sandbox_pipeline": await bench_sandbox_pipeline(),
        "token_cost_profiles": measure_token_cost_profiles(),
        "live_llm": None,
    }
    if live:
        resolved_model = (model or settings.llm_model).strip()
        report["live_llm"] = await bench_live_llm(settings, resolved_model)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run latency & token cost benchmarks for ai-fullstack.")
    parser.add_argument("--live", action="store_true", help="Also benchmark real upstream LLM TTFT/tokens.")
    parser.add_argument("--model", type=str, default=None, help="Override LLM model name when --live is set.")
    parser.add_argument("--save-json", type=Path, default=None)
    parser.add_argument("--write-markdown", type=Path, default=None)
    args = parser.parse_args()

    try:
        report = asyncio.run(run_all_benchmarks(live=args.live, model=args.model))
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print("\n=== ai-fullstack Latency & Token Cost Benchmark ===")
    for row in report["hybrid_rag"]:
        print(
            f"  Hybrid RAG ({row['corpus_chunks']:>3} chunks): "
            f"P50={row['p50_ms']:.3f}ms P95={row['p95_ms']:.3f}ms QPS={row['qps']}"
        )
    ui = report["ui_compiler"]
    print(f"  StreamingUiCompiler    : P50={ui['p50_ms']:.3f}ms P95={ui['p95_ms']:.3f}ms QPS={ui['qps']}")
    sbx = report["sandbox_pipeline"]
    print(f"  Sandbox Agent Pipeline : P50={sbx['p50_ms']:.3f}ms P95={sbx['p95_ms']:.3f}ms QPS={sbx['qps']}")
    for row in report["token_cost_profiles"]:
        print(
            f"  Tokens [{row['profile']}]: "
            f"in={row['prompt_tokens']} out={row['completion_tokens']} "
            f"est=¥{row['est_cost_per_1k_turns_cny']:.4f}/1k turns"
        )

    if args.save_json:
        args.save_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved JSON report to {args.save_json}")
    if args.write_markdown:
        args.write_markdown.parent.mkdir(parents=True, exist_ok=True)
        args.write_markdown.write_text(render_markdown(report), encoding="utf-8")
        print(f"Wrote Markdown report to {args.write_markdown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
