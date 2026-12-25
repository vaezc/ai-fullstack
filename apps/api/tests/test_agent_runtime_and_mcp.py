import json
import uuid
from typing import Any

import httpx
import pytest
from starlette.requests import Request

from app.core.config import Settings
from app.routers import chat as chat_router
from app.services.agent import RetrievedMemory, ToolExecutionResult
from app.services.context_budget import (
    COMPACTION_METADATA_TYPE,
    assemble_budgeted_context,
    build_cache_warm_compaction_messages,
    extract_active_compaction_window,
)
from app.services.document_parser import ParsedBlock, ParsedDocument
from app.services.document_slicing import MAX_SLICE_PAGES, slice_parsed_document
from app.services.llm import LLMStreamChunk, LLMToolCall, LLMUsage
from app.services.mcp_protocol import MCP_PROTOCOL_VERSION, handle_mcp_jsonrpc
from app.services.skills import get_skill, select_dynamic_skills
from app.services.rag import (
    RetrievedChunk,
    fuse_rrf,
    rerank_chunks,
    score_lexical_bm25,
)
from evals.run_rag_eval import load_rag_dataset, run_rag_eval


def _parse_sse_events(blocks: list[str]) -> list[tuple[str, dict[str, Any]]]:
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


class _DummyRequest:
    async def is_disconnected(self) -> bool:
        return False


def test_lexical_bm25_and_rrf_rescue_exact_code_match() -> None:
    id_distractor = uuid.uuid4()
    id_exact = uuid.uuid4()
    id_other = uuid.uuid4()

    chunks = [
        RetrievedChunk(
            chunk_id=id_distractor,
            document_id=id_distractor,
            filename="vpn-overview.md",
            chunk_index=0,
            content="公司远程办公 VPN 使用指南与安全合规说明，支持研发与运维同事接入内网。",
            score=0.89,
        ),
        RetrievedChunk(
            chunk_id=id_exact,
            document_id=id_exact,
            filename="vpn-errors.md",
            chunk_index=0,
            content="客户端报错 ERR-VPN-403 表示账号未绑定研发安全组或连续 90 天未登录被冻结。",
            score=0.72,
        ),
        RetrievedChunk(
            chunk_id=id_other,
            document_id=id_other,
            filename="travel.md",
            chunk_index=0,
            content="一线城市出差住宿报销上限为 650 元/晚，需在 15 个工作日内提交。",
            score=0.21,
        ),
    ]

    # Simulate dense vector ranking the general VPN overview #1 and exact error doc #2
    vector_hits = [chunks[0], chunks[1], chunks[2]]
    lexical_hits = score_lexical_bm25("ERR-VPN-403 报错原因", chunks)
    assert lexical_hits[0].chunk_id == id_exact

    fused = fuse_rrf(vector_hits, lexical_hits, rrf_k=60, top_k=3)
    assert fused[0].chunk_id == id_exact
    assert fused[0].retrieval_mode == "hybrid"
    assert fused[0].lexical_rank == 1
    assert fused[0].vector_rank == 2


@pytest.mark.asyncio
async def test_rerank_chunks_applies_order_and_falls_back_cleanly() -> None:
    c1 = RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="a.md",
        chunk_index=0,
        content="first doc",
        score=0.9,
        retrieval_mode="hybrid",
    )
    c2 = RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="b.md",
        chunk_index=0,
        content="second doc",
        score=0.7,
        retrieval_mode="hybrid",
    )

    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://reranker.local/v1/rerank"
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "relevance_score": 0.98}, {"index": 0, "relevance_score": 0.42}]},
        )

    settings = Settings(
        rag_rerank_api_base="http://reranker.local/v1",
        rag_rerank_model="bge-reranker-v2",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        ranked = await rerank_chunks("query", [c1, c2], settings, http_client=client)
    assert [c.filename for c in ranked] == ["b.md", "a.md"]
    assert ranked[0].retrieval_mode == "hybrid+rerank"
    assert ranked[0].score == 0.98

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        fallback = await rerank_chunks("query", [c1, c2], settings, http_client=client)
    assert [c.filename for c in fallback] == ["a.md", "b.md"]


@pytest.mark.asyncio
async def test_rag_golden_eval_meets_baseline_thresholds() -> None:
    dataset = load_rag_dataset()
    report = await run_rag_eval(dataset, Settings(), use_live_embeddings=False, rrf_k=60, top_k=3)
    hybrid_summary = report["summary"]["hybrid"]
    assert hybrid_summary["total_queries"] == 16
    assert hybrid_summary["recall_at_3"] >= 0.95
    assert hybrid_summary["mrr_at_3"] >= 0.90


def test_context_budget_trims_oldest_history_and_excess_rag() -> None:
    memories = [
        RetrievedMemory(id=uuid.uuid4(), category="preference", content="回答尽量简洁" * 8, score=0.95),
        RetrievedMemory(id=uuid.uuid4(), category="fact", content="长期背景信息" * 30, score=0.70),
    ]
    rag_chunks = [
        RetrievedChunk(
            chunk_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            filename=f"doc-{i}.md",
            chunk_index=i,
            content=("制度条款说明与具体标准内容。" * 25),
            score=round(0.95 - i * 0.1, 2),
        )
        for i in range(4)
    ]
    history = [
        {"role": "user", "content": f"旧问题 {i}：" + ("测试历史对话内容与上下文明细" * 20)}
        for i in range(6)
    ] + [{"role": "user", "content": "最新核心提问：VPN 怎么开通？"}]

    messages, selected_chunks, selected_memories, report = assemble_budgeted_context(
        system_prompt="You are a helpful AI assistant.",
        memories=memories,
        rag_chunks=rag_chunks,
        history_messages=history,
        max_context_tokens=300,
    )

    assert messages[0]["role"] == "system"
    assert messages[-1]["content"] == "最新核心提问：VPN 怎么开通？"
    assert report.used_tokens <= report.max_tokens
    assert report.dropped_history_count >= 1
    assert report.dropped_rag_count >= 1
    assert len(selected_chunks) >= 1
    assert len(selected_memories) >= 1
    assert report.needs_compaction is True


def test_context_budget_preserves_static_prefix_for_kv_cache() -> None:
    """Dynamic RAG/memories must sit AFTER stable history so provider Prefix Cache hits."""
    base_system = "You are an enterprise IT/HR assistant."
    stable_history = [
        {"role": "user", "content": "一线城市住宿标准是多少？"},
        {"role": "assistant", "content": "一线城市住宿上限 650 元/晚。"},
        {"role": "user", "content": "餐补呢？"},
        {"role": "assistant", "content": "餐补 120 元/天。"},
    ]

    turn_a_msgs, _, _, report_a = assemble_budgeted_context(
        system_prompt=base_system,
        memories=[
            RetrievedMemory(id=uuid.uuid4(), category="preference", content="常去上海出差", score=0.9)
        ],
        rag_chunks=[
            RetrievedChunk(
                chunk_id=uuid.uuid4(),
                document_id=uuid.uuid4(),
                filename="hr.md",
                chunk_index=0,
                content="出差住宿报销需附发票。",
                score=0.92,
            )
        ],
        history_messages=[*stable_history, {"role": "user", "content": "帮我算 3 天费用"}],
        max_context_tokens=4000,
    )

    # Next turn has completely different recalled RAG & memory, but same prefix [0..4].
    turn_b_msgs, _, _, report_b = assemble_budgeted_context(
        system_prompt=base_system,
        memories=[
            RetrievedMemory(id=uuid.uuid4(), category="fact", content="所属部门：研发部", score=0.88)
        ],
        rag_chunks=[
            RetrievedChunk(
                chunk_id=uuid.uuid4(),
                document_id=uuid.uuid4(),
                filename="it.md",
                chunk_index=1,
                content="VPN 开通时效 4 小时。",
                score=0.95,
            )
        ],
        history_messages=[*stable_history, {"role": "user", "content": "顺便帮我查 VPN 开通"}],
        max_context_tokens=4000,
    )

    # [0] static system + [1..4] stable history must be byte-for-byte identical across turns.
    assert turn_a_msgs[:5] == turn_b_msgs[:5]
    # Dynamic context sits right before the latest user message, never before history.
    assert turn_a_msgs[5]["role"] == "system"
    assert "出差住宿报销" in turn_a_msgs[5]["content"]
    assert turn_a_msgs[-1] == {"role": "user", "content": "帮我算 3 天费用"}
    assert report_a.prefix_cache_eligible_pct > 0.0
    assert report_b.static_prefix_tokens == report_a.static_prefix_tokens


def test_cache_warm_compaction_appends_tail_only_and_extracts_active_window() -> None:
    """Cache-warm compaction must keep warm turn prefix intact and anchor future windows."""
    prompt_messages = [
        {"role": "system", "content": "Base system prompt."},
        {"role": "user", "content": "问题 1"},
        {"role": "assistant", "content": "回答 1"},
        {"role": "user", "content": "问题 2"},
    ]
    compaction_msgs = build_cache_warm_compaction_messages(
        prompt_messages=prompt_messages,
        assistant_reply="回答 2",
    )

    # Exact prefix preserved for KV Cache hit; only assistant reply + tail prompt appended.
    assert compaction_msgs[: len(prompt_messages)] == prompt_messages
    assert compaction_msgs[-2] == {"role": "assistant", "content": "回答 2"}
    assert compaction_msgs[-1]["role"] == "user"
    assert "摘要" in compaction_msgs[-1]["content"]

    class _FakeMsg:
        def __init__(self, role: str, content: str, metadata_json: dict | None = None) -> None:
            self.role = role
            self.content = content
            self.metadata_json = metadata_json

    db_history = [
        _FakeMsg("user", "很早的问题"),
        _FakeMsg("assistant", "很早的回答"),
        _FakeMsg(
            "system",
            "员工确认常驻上海，已咨询一线城市 650 元/晚住宿标准。",
            {"type": COMPACTION_METADATA_TYPE},
        ),
        _FakeMsg("user", "继续帮我提一个出差特批工单"),
    ]
    summary, active_turns = extract_active_compaction_window(db_history)
    assert summary == "员工确认常驻上海，已咨询一线城市 650 元/晚住宿标准。"
    assert active_turns == [{"role": "user", "content": "继续帮我提一个出差特批工单"}]

    assembled, _, _, report = assemble_budgeted_context(
        system_prompt="Base system prompt.",
        memories=[],
        rag_chunks=[],
        history_messages=active_turns,
        max_context_tokens=2000,
        conversation_summary=summary,
    )
    assert report.has_summary is True
    assert assembled[0] == {"role": "system", "content": "Base system prompt."}
    assert "历史对话压缩摘要" in assembled[1]["content"]
    assert assembled[-1] == {"role": "user", "content": "继续帮我提一个出差特批工单"}


@pytest.mark.asyncio
async def test_react_loop_enforces_max_steps_guardrail(monkeypatch: pytest.MonkeyPatch) -> None:
    calls_seen = 0

    async def infinite_read_tool_llm(**kwargs):
        nonlocal calls_seen
        calls_seen += 1
        if calls_seen < 3:
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                finish_reason="tool_calls",
                model="deepseek-flash",
                tool_calls=[
                    LLMToolCall(id=f"call_{calls_seen}", name="list_my_tickets", arguments="{}")
                ],
            )
        else:
            # On final step (step == max_steps), read-only tools are no longer exposed.
            tool_names = {t["function"]["name"] for t in (kwargs.get("tools") or [])}
            assert "list_my_tickets" not in tool_names
            yield LLMStreamChunk(delta="已汇总完成。", model="deepseek-flash")
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=15, completion_tokens=5, total_tokens=20),
                finish_reason="stop",
                model="deepseek-flash",
            )

    async def fake_read_tool(**_kwargs):
        return ToolExecutionResult(
            tool_name="list_my_tickets",
            status="completed",
            summary="查到 0 条历史工单",
            output_json='{"count":0,"tickets":[]}',
            duration_ms=2.0,
        )

    async def fake_persist(**_kwargs):
        return uuid.uuid4()

    monkeypatch.setattr(chat_router, "stream_chat_completion", infinite_read_tool_llm)
    monkeypatch.setattr(chat_router, "execute_read_only_tool", fake_read_tool)
    monkeypatch.setattr(chat_router, "_persist_assistant_result", fake_persist)
    monkeypatch.setattr(chat_router, "schedule_memory_consolidation", lambda **_: None)

    chunks = []
    async for raw in chat_router._stream_and_persist_reply(
        request=_DummyRequest(),  # type: ignore[arg-type]
        request_id="req-max-steps",
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        conversation_title="护栏测试",
        user_message_id=uuid.uuid4(),
        user_prompt="循环查询工单",
        effective_model="deepseek-flash",
        provider="openai-compatible",
        rag_enabled=False,
        prompt_messages=[{"role": "user", "content": "循环查询工单"}],
        citations=[],
        memories_payload=[],
        context_budget=None,
        settings=Settings(agent_max_steps=3),
    ):
        chunks.append(raw)

    assert calls_seen == 3
    events = _parse_sse_events(chunks)
    assert events[-1][0] == "done"
    assert len(events[-1][1]["tool_steps"]) == 2


@pytest.mark.asyncio
async def test_react_loop_auto_executes_read_only_tool_then_streams_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_count = 0
    persisted_payload: dict[str, Any] = {}

    async def fake_stream_chat_completion(**kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            assert any(t["function"]["name"] == "list_my_tickets" for t in kwargs["tools"])
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=30, completion_tokens=10, total_tokens=40),
                finish_reason="tool_calls",
                model="deepseek-flash",
                tool_calls=[
                    LLMToolCall(id="call_tickets_1", name="list_my_tickets", arguments='{"limit": 3}')
                ],
            )
        else:
            # Verify the tool observation was appended into loop_messages
            roles = [m["role"] for m in kwargs["messages"]]
            assert "tool" in roles
            yield LLMStreamChunk(delta="查到你有一条待受理的 VPN 工单 `TK-20261220-AB12`。", model="deepseek-flash")
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=60, completion_tokens=20, total_tokens=80),
                finish_reason="stop",
                model="deepseek-flash",
            )

    async def fake_execute_read_only_tool(**kwargs):
        assert kwargs["tool_name"] == "list_my_tickets"
        return ToolExecutionResult(
            tool_name="list_my_tickets",
            status="completed",
            summary="查到 1 条历史工单（最新：TK-20261220-AB12）",
            output_json=json.dumps({"count": 1, "tickets": [{"ticket_no": "TK-20261220-AB12", "status": "待受理"}]}),
            duration_ms=4.2,
        )

    async def fake_persist(**kwargs):
        persisted_payload.update(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(chat_router, "stream_chat_completion", fake_stream_chat_completion)
    monkeypatch.setattr(chat_router, "execute_read_only_tool", fake_execute_read_only_tool)
    monkeypatch.setattr(chat_router, "_persist_assistant_result", fake_persist)
    monkeypatch.setattr(chat_router, "schedule_memory_consolidation", lambda **_: None)

    chunks = []
    async for raw in chat_router._stream_and_persist_reply(
        request=_DummyRequest(),  # type: ignore[arg-type]
        request_id="req-react-1",
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        conversation_title="工单查询",
        user_message_id=uuid.uuid4(),
        user_prompt="帮我查下我最近提的工单状态",
        effective_model="deepseek-flash",
        provider="openai-compatible",
        rag_enabled=True,
        prompt_messages=[{"role": "user", "content": "帮我查下我最近提的工单状态"}],
        citations=[],
        memories_payload=[],
        context_budget={"max_tokens": 6000, "used_tokens": 50},
        settings=Settings(agent_max_steps=4),
    ):
        chunks.append(raw)

    events = _parse_sse_events(chunks)
    event_names = [name for name, _ in events]
    assert event_names == ["meta", "tool_step", "tool_step", "delta", "done"]
    assert events[1][1]["status"] == "running"
    assert events[2][1]["status"] == "completed"
    assert events[2][1]["tool_name"] == "list_my_tickets"
    # Accumulated usage across both LLM turns: 30+60=90 prompt, 10+20=30 completion
    assert events[-1][1]["usage"] == {"prompt_tokens": 90, "completion_tokens": 30, "total_tokens": 120}
    assert len(persisted_payload["tool_steps"]) == 1
    assert persisted_payload["tool_steps"][0]["tool_name"] == "list_my_tickets"


@pytest.mark.asyncio
async def test_react_loop_read_tool_then_hitl_write_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    step_idx = 0

    async def fake_stream_chat_completion(**kwargs):
        nonlocal step_idx
        step_idx += 1
        if step_idx == 1:
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=20, completion_tokens=8, total_tokens=28),
                finish_reason="tool_calls",
                model="deepseek-flash",
                tool_calls=[
                    LLMToolCall(id="call_kb_1", name="search_knowledge_base", arguments='{"query": "VPN 权限"}')
                ],
            )
        else:
            yield LLMStreamChunk(
                usage=LLMUsage(prompt_tokens=45, completion_tokens=15, total_tokens=60),
                finish_reason="tool_calls",
                model="deepseek-flash",
                tool_calls=[
                    LLMToolCall(
                        id="call_ticket_2",
                        name="create_service_ticket",
                        arguments=json.dumps(
                            {
                                "category": "it_support",
                                "priority": "high",
                                "title": "申请开通公司 VPN 权限",
                                "description": "研发出差需要访问内网 GitLab 与测试环境。",
                            },
                            ensure_ascii=False,
                        ),
                    )
                ],
            )

    async def fake_execute_read_only_tool(**_kwargs):
        return ToolExecutionResult(
            tool_name="search_knowledge_base",
            status="completed",
            summary="命中 1 条知识库切片（企业IT服务规范.md 等）",
            output_json=json.dumps({"hits": [{"filename": "企业IT服务规范.md", "content": "研发岗位4小时内开通VPN"}]}),
            duration_ms=6.5,
        )

    async def fake_persist_interrupt(**kwargs):
        proposal = kwargs["tool_proposal"]
        return (
            {
                "run_id": str(uuid.uuid4()),
                "status": "waiting_approval",
                "tool_name": proposal.tool_name,
                "tool_args": proposal.tool_args,
                "reason": proposal.reason,
            },
            str(uuid.uuid4()),
        )

    monkeypatch.setattr(chat_router, "stream_chat_completion", fake_stream_chat_completion)
    monkeypatch.setattr(chat_router, "execute_read_only_tool", fake_execute_read_only_tool)
    monkeypatch.setattr(chat_router, "_persist_hitl_interrupt", fake_persist_interrupt)

    chunks = []
    async for raw in chat_router._stream_and_persist_reply(
        request=_DummyRequest(),  # type: ignore[arg-type]
        request_id="req-react-hitl",
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        conversation_title="VPN 提单",
        user_message_id=uuid.uuid4(),
        user_prompt="查一下 VPN 开通规范，顺便帮我提个开通工单",
        effective_model="deepseek-flash",
        provider="openai-compatible",
        rag_enabled=True,
        prompt_messages=[{"role": "user", "content": "查一下 VPN 开通规范，顺便帮我提个开通工单"}],
        citations=[],
        memories_payload=[],
        context_budget=None,
        settings=Settings(agent_max_steps=4),
    ):
        chunks.append(raw)

    events = _parse_sse_events(chunks)
    assert [name for name, _ in events] == ["meta", "tool_step", "tool_step", "interrupt", "done"]
    assert events[3][1]["tool_name"] == "create_service_ticket"
    assert events[4][1]["interrupted"] is True
    assert len(events[4][1]["tool_steps"]) == 1


@pytest.mark.asyncio
async def test_mcp_jsonrpc_protocol_lifecycle_and_tool_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uid = uuid.uuid4()
    settings = Settings()

    init_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        user_id=uid,
        settings=settings,
    )
    assert init_res is not None
    assert init_res["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert init_res["result"]["serverInfo"]["name"] == "ai-workspace-mcp"

    notif_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        user_id=uid,
        settings=settings,
    )
    assert notif_res is None

    tools_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        user_id=uid,
        settings=settings,
    )
    tool_names = [t["name"] for t in tools_res["result"]["tools"]]  # type: ignore[index]
    assert set(tool_names) == {
        "search_knowledge_base",
        "inspect_document_slice",
        "list_service_tickets",
        "list_user_memories",
        "propose_service_ticket",
    }

    resources_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
        user_id=uid,
        settings=settings,
    )
    uris = [r["uri"] for r in resources_res["result"]["resources"]]  # type: ignore[index]
    assert "workspace://documents" in uris
    assert "workspace://tickets" in uris

    async def fake_read_tool(**kwargs):
        assert kwargs["tool_name"] == "search_knowledge_base"
        assert kwargs["user_id"] == uid
        return ToolExecutionResult(
            tool_name="search_knowledge_base",
            status="completed",
            summary="ok",
            output_json=json.dumps({"hits": [{"filename": "policy.md", "score": 0.91}]}),
            duration_ms=3.1,
        )

    monkeypatch.setattr("app.services.mcp_protocol.execute_read_only_tool", fake_read_tool)

    call_res = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "search_knowledge_base", "arguments": {"query": "差旅住宿"}},
        },
        user_id=uid,
        settings=settings,
    )
    assert call_res is not None
    assert call_res["result"]["isError"] is False
    parsed_text = json.loads(call_res["result"]["content"][0]["text"])
    assert parsed_text["hits"][0]["filename"] == "policy.md"

    unknown_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 5, "method": "unknown/method"},
        user_id=uid,
        settings=settings,
    )
    assert unknown_res is not None
    assert unknown_res["error"]["code"] == -32601


def test_document_slicing_outline_full_cap_and_token_savings() -> None:
    blocks = []
    for page in range(1, 21):
        blocks.append(
            ParsedBlock(
                page_number=page,
                block_type="text",
                content=f"第 {page} 页正文条款与制度说明。" + ("详细合规细则与流程要求。" * 50),
            )
        )
        if page in {14, 15}:
            blocks.append(
                ParsedBlock(
                    page_number=page,
                    block_type="table",
                    content=f"| 城市级别 | 第{page}页住宿上限 | 餐补 |\n| 一线 | 650元/晚 | 120元/天 |",
                )
            )
    parsed = ParsedDocument(parser="mineru", page_count=20, blocks=blocks)
    doc_id = str(uuid.uuid4())

    # 1. Outline scan should be tiny compared to stuffing all 20 pages.
    outline = slice_parsed_document(
        parsed,
        document_id=doc_id,
        filename="employee-handbook.pdf",
        mode="outline",
    )
    assert outline["mode"] == "outline"
    assert outline["total_pages"] == 20
    assert len(outline["pages"]) == 20
    assert outline["pages"][13]["block_counts"]["table"] == 1
    assert outline["token_savings_pct"] >= 60.0

    # 2. Targeted table-only slice on pages 14-15 saves >90% tokens.
    table_slice = slice_parsed_document(
        parsed,
        document_id=doc_id,
        filename="employee-handbook.pdf",
        mode="full",
        start_page=14,
        end_page=15,
        block_types=["table"],
        content_layers=["page_text", "page_image"],
    )
    assert table_slice["returned_range"] == [14, 15]
    assert table_slice["truncated_by_page_limit"] is False
    assert all(
        blk["block_type"] == "table"
        for p in table_slice["pages"]
        for blk in p["blocks"]
    )
    assert table_slice["token_savings_pct"] >= 90.0
    assert table_slice["degraded_content_layers"] == ["page_image"]

    # 3. Hard page cap prevents context blowup when requesting 1..20.
    capped = slice_parsed_document(
        parsed,
        document_id=doc_id,
        filename="employee-handbook.pdf",
        mode="full",
        start_page=1,
        end_page=20,
    )
    assert capped["returned_range"] == [1, MAX_SLICE_PAGES]
    assert capped["truncated_by_page_limit"] is True


def test_dynamic_skills_inject_into_tail_without_breaking_prefix_cache() -> None:
    base_system = "You are an enterprise IT/HR assistant."
    stable_history = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好，请问有什么需要帮忙？"},
    ]

    # Turn 1: document slicing intent triggers document_slicing_sop
    doc_skills = select_dynamic_skills("帮我看一下 PDF 手册第 14 页的跨页表格", has_rag_chunks=True)
    assert [s.name for s in doc_skills][:1] == ["document_slicing_sop"]

    # Turn 2: ticket intent triggers service_ticket_triage
    ticket_skills = select_dynamic_skills("VPN 报错帮我提个工单", has_rag_chunks=False)
    assert "service_ticket_triage" in [s.name for s in ticket_skills]

    msgs_a, _, _, report_a = assemble_budgeted_context(
        system_prompt=base_system,
        memories=[],
        rag_chunks=[],
        history_messages=[*stable_history, {"role": "user", "content": "看第 14 页表格"}],
        max_context_tokens=4000,
        dynamic_skills=doc_skills,
    )
    msgs_b, _, _, report_b = assemble_budgeted_context(
        system_prompt=base_system,
        memories=[],
        rag_chunks=[],
        history_messages=[*stable_history, {"role": "user", "content": "提 VPN 工单"}],
        max_context_tokens=4000,
        dynamic_skills=ticket_skills,
    )

    # Static prefix [system_prompt + older_history] stays byte-for-byte identical despite different skills.
    assert msgs_a[:3] == msgs_b[:3]
    assert report_a.static_prefix_tokens == report_b.static_prefix_tokens
    assert "document_slicing_sop" in report_a.loaded_skills
    assert "service_ticket_triage" in report_b.loaded_skills
    assert report_a.skill_tokens > 0
    assert get_skill("document_slicing_sop") is not None


@pytest.mark.asyncio
async def test_mcp_prompts_and_document_slice_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uid = uuid.uuid4()
    settings = Settings()

    prompts_res = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 10, "method": "prompts/list", "params": {}},
        user_id=uid,
        settings=settings,
    )
    assert prompts_res is not None
    prompt_names = {p["name"] for p in prompts_res["result"]["prompts"]}
    assert {"document_slicing_sop", "service_ticket_triage", "generative_ui_contract"} <= prompt_names

    get_res = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "prompts/get",
            "params": {"name": "document_slicing_sop"},
        },
        user_id=uid,
        settings=settings,
    )
    assert get_res is not None
    assert "inspect_document_slice" in get_res["result"]["messages"][0]["content"]["text"]

    async def fake_read_tool(**kwargs):
        assert kwargs["tool_name"] == "inspect_document_slice"
        args = json.loads(kwargs["raw_arguments"])
        assert args["start_page"] == 14
        return ToolExecutionResult(
            tool_name="inspect_document_slice",
            status="completed",
            summary="已切片精读 P14-P15",
            output_json=json.dumps(
                {"mode": "full", "returned_range": [14, 15], "token_savings_pct": 91.5},
                ensure_ascii=False,
            ),
            duration_ms=2.5,
        )

    monkeypatch.setattr("app.services.mcp_protocol.execute_read_only_tool", fake_read_tool)

    slice_res = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "inspect_document_slice",
                "arguments": {"document_id": str(uuid.uuid4()), "start_page": 14, "end_page": 15},
            },
        },
        user_id=uid,
        settings=settings,
    )
    assert slice_res is not None
    assert slice_res["result"]["isError"] is False
    payload = json.loads(slice_res["result"]["content"][0]["text"])
    assert payload["token_savings_pct"] == 91.5
