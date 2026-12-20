import json
import uuid
from typing import Any

import pytest

from app.core.config import Settings
from app.routers import chat as chat_router
from app.services.llm import LLMStreamChunk, LLMUsage
from app.services.ui_compiler import (
    StreamingUiCompiler,
    repair_partial_json,
    validate_ui_widget,
)
from evals.run_agent_eval import load_agent_dataset, run_agent_eval


class _DummyRequest:
    async def is_disconnected(self) -> bool:
        return False


def _parse_sse(blocks: list[str]) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for raw in blocks:
        event_name = "message"
        data_lines: list[str] = []
        for line in raw.strip().splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_repair_partial_json_auto_closes_nested_midstream_payload() -> None:
    truncated = (
        '{"type":"checklist","title":"入职办理清单","items":['
        '{"id":"1","label":"申请 VPN 权限"},'
        '{"id":"2","label":"绑定 MFA'
    )
    repaired = repair_partial_json(truncated)
    assert repaired is not None
    assert repaired["type"] == "checklist"
    assert repaired["title"] == "入职办理清单"
    assert len(repaired["items"]) == 2
    assert repaired["items"][1]["label"] == "绑定 MFA"


def test_streaming_ui_compiler_emits_progressive_patches_and_strips_raw_fence() -> None:
    compiler = StreamingUiCompiler()
    full_stream = (
        "以下是你的差旅标准试算：\n"
        "```ui-widget\n"
        '{"type":"checklist","title":"出差报销清单","items":['
        '{"id":"1","label":"保留电子行程单"},'
        '{"id":"2","label":"核对一线城市 650 元/晚标准"},'
        '{"id":"3","label":"15 个工作日内提交报销单"}'
        "]}\n"
        "```\n"
        "祝出差顺利。"
    )

    prose_parts: list[str] = []
    patches = []
    for i in range(0, len(full_stream), 15):
        text_delta, new_patches = compiler.feed(full_stream[i : i + 15])
        if text_delta:
            prose_parts.append(text_delta)
        patches.extend(new_patches)
    tail_text, tail_patches = compiler.finalize()
    if tail_text:
        prose_parts.append(tail_text)
    patches.extend(tail_patches)

    prose = "".join(prose_parts)
    assert "```ui-widget" not in prose
    assert "以下是你的差旅标准试算：" in prose
    assert "祝出差顺利。" in prose

    streaming_patches = [p for p in patches if p.status == "streaming"]
    complete_patches = [p for p in patches if p.status == "complete"]
    assert len(streaming_patches) >= 1, "Expected progressive mid-stream ui_patch updates"
    assert len(complete_patches) == 1
    assert len(compiler.widgets) == 1
    assert len(compiler.widgets[0]["items"]) == 3


def test_ui_compiler_blocks_non_whitelisted_types_and_strips_script_tags() -> None:
    assert validate_ui_widget({"type": "raw_html", "title": "x"}, "w1") is None

    sanitized = validate_ui_widget(
        {
            "type": "action_card",
            "title": "工单指引<script>alert(1)</script>",
            "description": "正常描述",
            "actions": [{"label": "提单", "prompt": "帮我提一个IT工单：VPN 故障"}],
        },
        "w2",
    )
    assert sanitized is not None
    assert "<script" not in sanitized["title"].lower()

    # Malformed block degrades cleanly back to prose rather than crashing
    compiler = StreamingUiCompiler()
    text_a, patches_a = compiler.feed("前文\n```ui-widget\n{not valid at all!!!\n```\n后文")
    text_b, patches_b = compiler.finalize()
    assert compiler.widgets == []
    assert patches_a == [] and patches_b == []
    assert "前文" in (text_a + text_b) and "后文" in (text_a + text_b)


@pytest.mark.asyncio
async def test_chat_stream_emits_ui_patch_and_persists_ui_widgets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    persisted: dict[str, Any] = {}

    async def fake_stream(**_kwargs):
        full = (
            "这里为你生成差旅试算器：\n```ui-widget\n"
            '{"type":"calculator","title":"差旅试算","currency":"元",'
            '"fields":[{"id":"days","label":"天数","kind":"slider","min":1,"max":10,"step":1,"default":3,"unit":"天"},'
            '{"id":"rate","label":"标准","kind":"select","default":650,"options":[{"label":"一线","value":650}]}],'
            '"formula":{"label":"总额","qty_field":"days","rate_field":"rate","extra_per_unit":120}}\n'
            "```\n可以拖动滑块试算。"
        )
        for i in range(0, len(full), 25):
            yield LLMStreamChunk(delta=full[i : i + 25], model="deepseek-flash")
        yield LLMStreamChunk(
            usage=LLMUsage(prompt_tokens=40, completion_tokens=60, total_tokens=100),
            finish_reason="stop",
            model="deepseek-flash",
        )

    async def fake_persist(**kwargs):
        persisted.update(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(chat_router, "stream_chat_completion", fake_stream)
    monkeypatch.setattr(chat_router, "_persist_assistant_result", fake_persist)
    monkeypatch.setattr(chat_router, "schedule_memory_consolidation", lambda **_: None)

    chunks = []
    async for raw in chat_router._stream_and_persist_reply(
        request=_DummyRequest(),  # type: ignore[arg-type]
        request_id="req-genui-1",
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        conversation_title="差旅试算",
        user_message_id=uuid.uuid4(),
        user_prompt="上海出差报销多少",
        effective_model="deepseek-flash",
        provider="openai-compatible",
        rag_enabled=True,
        prompt_messages=[{"role": "user", "content": "上海出差报销多少"}],
        citations=[],
        memories_payload=[],
        context_budget=None,
        settings=Settings(),
    ):
        chunks.append(raw)

    events = _parse_sse(chunks)
    ui_patches = [payload for name, payload in events if name == "ui_patch"]
    assert any(p["status"] == "streaming" for p in ui_patches)
    assert ui_patches[-1]["status"] == "complete"
    assert ui_patches[-1]["widget"]["type"] == "calculator"
    assert persisted["ui_widgets"][0]["type"] == "calculator"
    assert "```ui-widget" not in persisted["content"]


def test_agent_trajectory_golden_eval_passes_100_percent() -> None:
    report = run_agent_eval(load_agent_dataset())
    assert report["summary"]["total_cases"] == 12
    assert report["summary"]["overall_pass_rate"] == 1.0
