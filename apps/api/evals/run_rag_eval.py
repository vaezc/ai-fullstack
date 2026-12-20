"""Reproducible RAG Retrieval Eval runner comparing Vector-Only, Lexical-Only, and Hybrid (RRF).

Usage (from apps/api):
  .venv/bin/python -m evals.run_rag_eval --save-report evals/rag_baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.core.config import Settings, get_settings
from app.services.rag import (
    RetrievedChunk,
    embed_text_local_hash,
    embed_texts,
    fuse_rrf,
    resolve_embedding_provider,
    score_lexical_bm25,
)

DEFAULT_RAG_DATASET_PATH = Path(__file__).resolve().parent / "rag_golden.json"


@dataclass(slots=True)
class RagQueryResult:
    query_id: str
    category: str
    expected_ids: list[str]
    top_ids: list[str]
    hit_at_1: bool
    hit_at_3: bool
    reciprocal_rank: float
    ndcg_at_3: float


def load_rag_dataset(path: Path = DEFAULT_RAG_DATASET_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, dot / (norm_a * norm_b))


def _evaluate_ranking(
    query_item: dict[str, Any],
    ranked_ids: list[str],
    top_k: int = 3,
) -> RagQueryResult:
    expected = set(query_item["expected_ids"])
    top_ids = ranked_ids[:top_k]

    hit_at_1 = bool(top_ids and top_ids[0] in expected)
    hit_at_3 = any(doc_id in expected for doc_id in top_ids)

    rr = 0.0
    for idx, doc_id in enumerate(top_ids, start=1):
        if doc_id in expected:
            rr = 1.0 / idx
            break

    dcg = sum(
        (1.0 / math.log2(idx + 1))
        for idx, doc_id in enumerate(top_ids, start=1)
        if doc_id in expected
    )
    ideal_hits = min(len(expected), top_k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1)) or 1.0
    ndcg = dcg / idcg

    return RagQueryResult(
        query_id=query_item["id"],
        category=query_item.get("category", "general"),
        expected_ids=list(query_item["expected_ids"]),
        top_ids=top_ids,
        hit_at_1=hit_at_1,
        hit_at_3=hit_at_3,
        reciprocal_rank=round(rr, 4),
        ndcg_at_3=round(ndcg, 4),
    )


def summarize_mode_results(results: list[RagQueryResult]) -> dict[str, Any]:
    total = len(results) or 1
    return {
        "total_queries": len(results),
        "recall_at_1": round(sum(1 for r in results if r.hit_at_1) / total, 4),
        "recall_at_3": round(sum(1 for r in results if r.hit_at_3) / total, 4),
        "mrr_at_3": round(sum(r.reciprocal_rank for r in results) / total, 4),
        "ndcg_at_3": round(sum(r.ndcg_at_3 for r in results) / total, 4),
    }


async def run_rag_eval(
    dataset: dict[str, Any],
    settings: Settings,
    *,
    use_live_embeddings: bool = False,
    rrf_k: int = 60,
    top_k: int = 3,
) -> dict[str, Any]:
    corpus_items = dataset["corpus"]
    queries = dataset["queries"]

    id_to_uuid = {
        item["id"]: uuid.uuid5(uuid.NAMESPACE_DNS, f"rag-eval-{item['id']}")
        for item in corpus_items
    }
    uuid_to_id = {val: key for key, val in id_to_uuid.items()}

    chunks = [
        RetrievedChunk(
            chunk_id=id_to_uuid[item["id"]],
            document_id=id_to_uuid[item["id"]],
            filename=item["filename"],
            chunk_index=int(item.get("chunk_index", 0)),
            content=item["content"],
            score=0.0,
        )
        for item in corpus_items
    ]

    if use_live_embeddings and resolve_embedding_provider(settings) == "openai-compatible":
        corpus_vectors, provider = await embed_texts([c.content for c in chunks], settings)
        query_vectors, _ = await embed_texts([q["query"] for q in queries], settings)
    else:
        provider = "local-hash"
        corpus_vectors = [embed_text_local_hash(c.content, settings.embedding_dim) for c in chunks]
        query_vectors = [embed_text_local_hash(q["query"], settings.embedding_dim) for q in queries]

    mode_results: dict[str, list[RagQueryResult]] = {
        "vector": [],
        "lexical": [],
        "hybrid": [],
    }

    for q_item, q_vec in zip(queries, query_vectors, strict=True):
        # Channel 1: Vector cosine ranking
        vec_scored = [
            RetrievedChunk(
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                filename=chunk.filename,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                score=round(_cosine_similarity(q_vec, doc_vec), 4),
                retrieval_mode="vector",
            )
            for chunk, doc_vec in zip(chunks, corpus_vectors, strict=True)
        ]
        vec_scored.sort(key=lambda c: (-c.score, c.chunk_index))
        vec_hits = [c for c in vec_scored if c.score > 0.0]

        # Channel 2: BM25 lexical ranking
        lex_hits = score_lexical_bm25(q_item["query"], chunks)

        # Channel 3: RRF hybrid fusion
        hybrid_hits = fuse_rrf(vec_hits, lex_hits, rrf_k=rrf_k, top_k=top_k)

        mode_results["vector"].append(
            _evaluate_ranking(q_item, [uuid_to_id[c.chunk_id] for c in vec_hits], top_k=top_k)
        )
        mode_results["lexical"].append(
            _evaluate_ranking(q_item, [uuid_to_id[c.chunk_id] for c in lex_hits], top_k=top_k)
        )
        mode_results["hybrid"].append(
            _evaluate_ranking(q_item, [uuid_to_id[c.chunk_id] for c in hybrid_hits], top_k=top_k)
        )

    summary = {
        mode: summarize_mode_results(results)
        for mode, results in mode_results.items()
    }
    return {
        "embedding_provider": provider,
        "rrf_k": rrf_k,
        "top_k": top_k,
        "summary": summary,
        "results": {
            mode: [asdict(item) for item in items]
            for mode, items in mode_results.items()
        },
    }


def _print_summary(report: dict[str, Any]) -> None:
    print(f"\n=== RAG Retrieval Eval (provider={report['embedding_provider']}, rrf_k={report['rrf_k']}) ===")
    print(f"{'Mode':<10} {'Recall@1':>10} {'Recall@3':>10} {'MRR@3':>10} {'NDCG@3':>10}")
    print("-" * 54)
    for mode in ("vector", "lexical", "hybrid"):
        s = report["summary"][mode]
        print(
            f"{mode:<10} "
            f"{s['recall_at_1'] * 100:>9.1f}% "
            f"{s['recall_at_3'] * 100:>9.1f}% "
            f"{s['mrr_at_3']:>10.4f} "
            f"{s['ndcg_at_3']:>10.4f}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RAG Hybrid vs Vector vs Lexical Eval.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_RAG_DATASET_PATH)
    parser.add_argument("--live", action="store_true", help="Use configured EMBEDDING_API_BASE instead of local-hash.")
    parser.add_argument("--rrf-k", type=int, default=60)
    parser.add_argument("--save-report", type=Path, default=None)
    args = parser.parse_args()

    settings = get_settings()
    dataset = load_rag_dataset(args.dataset)
    report = asyncio.run(
        run_rag_eval(dataset, settings, use_live_embeddings=args.live, rrf_k=args.rrf_k)
    )
    _print_summary(report)

    if args.save_report:
        args.save_report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved report to {args.save_report}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
