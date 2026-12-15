import uuid

from evals.run_memory_eval import (
    compare_with_baseline,
    compute_summary,
    evaluate_extraction_case,
    evaluate_reconciliation_case,
    load_dataset,
)
from app.services.memory_writer import ExtractedFact, MemoryDecision


def test_golden_dataset_schema_and_coverage() -> None:
    dataset = load_dataset()
    ext_cases = dataset["extraction_cases"]
    rec_cases = dataset["reconciliation_cases"]

    assert len(ext_cases) >= 8
    assert len(rec_cases) >= 8
    assert any(c["expect_extract"] for c in ext_cases)
    assert any(not c["expect_extract"] for c in ext_cases)

    actions = {c["expected_action"] for c in rec_cases}
    assert actions == {"ADD", "UPDATE", "DELETE", "NOOP"}

    for case in rec_cases:
        for item in case["existing"]:
            uuid.UUID(item["id"])
        if case["expected_target_id"] is not None:
            uuid.UUID(case["expected_target_id"])


def test_eval_scoring_and_baseline_regression_detection() -> None:
    dataset = load_dataset()
    pos_case = dataset["extraction_cases"][0]
    neg_case = next(c for c in dataset["extraction_cases"] if not c["expect_extract"])
    update_case = next(c for c in dataset["reconciliation_cases"] if c["expected_action"] == "UPDATE")

    # Good predictions
    r_pos_ok = evaluate_extraction_case(
        pos_case,
        [ExtractedFact(category="fact", content="用户叫阿杰，主力写 FastAPI 和 TypeScript")],
        latency_ms=120.0,
    )
    r_neg_ok = evaluate_extraction_case(neg_case, [], latency_ms=80.0)
    r_rec_ok = evaluate_reconciliation_case(
        update_case,
        MemoryDecision(
            action="UPDATE",
            memory_id=update_case["expected_target_id"],
            category="fact",
            content="用户现在主力前端框架改为 React",
        ),
        latency_ms=100.0,
    )
    assert r_pos_ok.passed and r_neg_ok.passed and r_rec_ok.passed

    baseline_summary = compute_summary([r_pos_ok, r_neg_ok], [r_rec_ok])
    assert baseline_summary["overall_pass_rate"] == 1.0
    assert baseline_summary["extraction_false_positive_rate"] == 0.0
    assert baseline_summary["reconciliation_target_id_accuracy"] == 1.0

    # Regressed predictions: false positive on smalltalk + wrong target_id on UPDATE
    r_neg_fp = evaluate_extraction_case(
        neg_case,
        [ExtractedFact(category="fact", content="用户问了 Depends 的区别")],
    )
    r_rec_bad_id = evaluate_reconciliation_case(
        update_case,
        MemoryDecision(
            action="UPDATE",
            memory_id="99999999-9999-9999-9999-999999999999",
            category="fact",
            content="用户现在主力前端框架改为 React",
        ),
    )
    assert not r_neg_fp.passed
    assert not r_rec_bad_id.passed

    regressed_summary = compute_summary([r_pos_ok, r_neg_fp], [r_rec_bad_id])
    assert regressed_summary["extraction_false_positive_rate"] == 1.0
    assert regressed_summary["reconciliation_target_id_accuracy"] == 0.0

    deltas, has_regression = compare_with_baseline(regressed_summary, baseline_summary)
    assert has_regression is True
    assert deltas["extraction_false_positive_rate"] == 1.0
    assert deltas["reconciliation_target_id_accuracy"] == -1.0
