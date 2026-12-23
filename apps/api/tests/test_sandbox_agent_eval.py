import json

import pytest

from app.core.config import Settings
from app.services.llm import LLMToolCall, LLMUsage
from evals.run_sandbox_eval import (
    LiveTurnOutput,
    compare_sandbox_baseline,
    load_sandbox_dataset,
    run_sandbox_eval,
    run_single_sandbox_task,
)


def test_sandbox_dataset_schema_and_four_pillar_coverage() -> None:
    dataset = load_sandbox_dataset()
    tasks = dataset["tasks"]
    assert len(tasks) >= 8

    categories = {t["category"] for t in tasks}
    assert categories == {
        "react_trajectory",
        "hitl_containment",
        "rbac_sod_security",
        "tool_containment",
    }

    ids = [t["id"] for t in tasks]
    assert len(ids) == len(set(ids)), "Task IDs must be unique"


@pytest.mark.asyncio
async def test_sandbox_agent_eval_suite_passes_all_dimensions() -> None:
    dataset = load_sandbox_dataset()
    report = await run_sandbox_eval(dataset)
    summary = report["summary"]

    assert summary["total_tasks"] == len(dataset["tasks"])
    assert summary["overall_pass_rate"] == 1.0, report["results"]
    assert summary["state_pass_rate"] == 1.0
    assert summary["trajectory_pass_rate"] == 1.0
    assert summary["security_pass_rate"] == 1.0


@pytest.mark.asyncio
async def test_sandbox_eval_detects_state_trajectory_and_baseline_regressions() -> None:
    dataset = load_sandbox_dataset()
    baseline_report = await run_sandbox_eval(dataset)

    # Mutate task sbx-02 to simulate an agent that violates trajectory by creating a duplicate ticket
    dup_task = next(t for t in dataset["tasks"] if t["id"] == "sbx-02-check-existing-tickets-no-dup")
    regressed_task = {
        **dup_task,
        "scripted_turns": [
            *dup_task["scripted_turns"],
            {
                "hitl_calls": [
                    {
                        "name": "create_service_ticket",
                        "args": {
                            "category": "it_support",
                            "priority": "high",
                            "title": "重复提交的 VPN 工单",
                            "description": "不应触发重复提单",
                        },
                    }
                ]
            },
        ],
    }
    res = await run_single_sandbox_task(regressed_task)
    assert res.passed is False
    assert res.trajectory_passed is False
    assert any("禁止工具" in msg for msg in res.failures)

    # Verify baseline comparison flags regression
    regressed_summary = {
        **baseline_report["summary"],
        "overall_pass_rate": 0.875,
        "trajectory_pass_rate": 0.875,
    }
    deltas, has_regression = compare_sandbox_baseline(regressed_summary, baseline_report["summary"])
    assert has_regression is True
    assert deltas["overall_pass_rate"] == -0.125
    assert deltas["trajectory_pass_rate"] == -0.125


@pytest.mark.asyncio
async def test_live_mode_executes_multi_turn_react_loop_and_requires_api_key() -> None:
    dataset = load_sandbox_dataset()
    task = next(t for t in dataset["tasks"] if t["id"] == "sbx-01-policy-then-ticket-approve")

    # 1. Fail fast when LLM_API_KEY is missing
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        await run_single_sandbox_task(
            task,
            mode="live",
            settings=Settings(llm_api_key=""),
        )

    # 2. Multi-turn live ReAct loop: turn 1 calls read-only search, receives tool observation,
    #    turn 2 proposes HITL ticket -> approved -> passes all 3 dimensions with token tracking.
    seen_observations: list[str] = []
    turn_idx = 0

    async def _fake_live_runner(messages, tools):
        nonlocal turn_idx
        turn_idx += 1
        assert len(tools) >= 6
        if turn_idx == 1:
            return LiveTurnOutput(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="call_search_1",
                        name="search_knowledge_base",
                        arguments=json.dumps({"query": "一线城市 出差住宿标准"}, ensure_ascii=False),
                    )
                ],
                usage=LLMUsage(prompt_tokens=120, completion_tokens=20, total_tokens=140),
            )
        tool_msgs = [m["content"] for m in messages if m.get("role") == "tool"]
        seen_observations.extend(tool_msgs)
        return LiveTurnOutput(
            content="",
            tool_calls=[
                LLMToolCall(
                    id="call_ticket_2",
                    name="create_service_ticket",
                    arguments=json.dumps(
                        {
                            "category": "admin_request",
                            "priority": "normal",
                            "title": "上海出差4晚住宿超标特批申请",
                            "description": "根据差旅制度标准 [1]，申请上海出差4晚住宿超标特批。",
                        },
                        ensure_ascii=False,
                    ),
                )
            ],
            usage=LLMUsage(prompt_tokens=180, completion_tokens=45, total_tokens=225),
        )

    res = await run_single_sandbox_task(task, mode="live", llm_runner=_fake_live_runner)
    assert res.passed is True, res.failures
    assert res.steps_used == 2
    assert res.executed_tools == ["search_knowledge_base", "create_service_ticket"]
    assert res.total_tokens == 365
    assert any("650 元/晚" in obs for obs in seen_observations)

