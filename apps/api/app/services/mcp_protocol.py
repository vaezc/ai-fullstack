"""Standard Model Context Protocol (MCP 2025-03-26) JSON-RPC 2.0 dispatcher.

Exposes user-scoped AI Workspace capabilities (Hybrid RAG search, Service Tickets,
Long-Term Memories, and HITL Ticket Proposals) over both Streamable HTTP (`POST /mcp`)
and local stdio (`python -m app.mcp_server`).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.db.session import async_session_factory
from app.models import AgentRun, Conversation, Document, ServiceTicket, UserMemory
from app.services.agent import (
    TICKET_CATEGORY_LABELS,
    TICKET_PRIORITY_LABELS,
    TICKET_STATUS_LABELS,
    build_tool_proposal_from_call,
    execute_read_only_tool,
)
from app.services.document_slicing import MAX_SLICE_PAGES, read_parsed_document_page_count
from app.services.skills import BUILTIN_SKILLS, get_skill

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_INFO = {
    "name": "ai-workspace-mcp",
    "version": "1.0.0",
}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_knowledge_base",
        "description": "Search the user's knowledge base using Hybrid Search (pgvector HNSW + BM25 RRF fusion).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 6,
                    "default": 3,
                    "description": "Maximum number of ranked chunks to return.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "inspect_document_slice",
        "description": (
            "Progressively inspect a parsed document by page range and block types without stuffing "
            f"the full file into context. Use mode='outline' to scan pages first, then mode='full' "
            f"(capped at {MAX_SLICE_PAGES} pages per call) to read specific pages or tables."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "UUID of the target document (from workspace://documents or search_knowledge_base).",
                },
                "mode": {
                    "type": "string",
                    "enum": ["outline", "full"],
                    "default": "full",
                    "description": "outline returns per-page block counts & previews; full returns sliced page blocks.",
                },
                "start_page": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "1-indexed start page (inclusive, used in full mode).",
                },
                "end_page": {
                    "type": "integer",
                    "minimum": 1,
                    "description": f"1-indexed end page (inclusive, capped at {MAX_SLICE_PAGES} pages).",
                },
                "block_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional filter such as ['table', 'formula', 'text'].",
                },
                "content_layers": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["page_text", "page_image"]},
                    "description": "Optional content layers; defaults to ['page_text'].",
                },
            },
            "required": ["document_id"],
        },
    },
    {
        "name": "list_service_tickets",
        "description": "List IT/HR/Admin service tickets owned by the authenticated user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "resolved", "cancelled"],
                    "description": "Optional status filter.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                },
            },
        },
    },
    {
        "name": "list_user_memories",
        "description": "Retrieve cross-thread long-term memories (facts, preferences, projects) for the user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional semantic query."},
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                },
            },
        },
    },
    {
        "name": "propose_service_ticket",
        "description": (
            "Create a durable HITL approval checkpoint (`waiting_approval`) for an IT/HR/Admin service ticket. "
            "Requires human confirmation in AI Workspace before committing the ticket."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["it_support", "hr_service", "admin_request"],
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "normal", "high", "urgent"],
                },
                "title": {"type": "string", "description": "Concise ticket title."},
                "description": {"type": "string", "description": "Clear issue or request description."},
            },
            "required": ["title", "description"],
        },
    },
]

MCP_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "workspace://documents",
        "name": "Knowledge Base Documents",
        "description": "List of documents indexed in the user's pgvector knowledge base.",
        "mimeType": "application/json",
    },
    {
        "uri": "workspace://tickets",
        "name": "Service Tickets",
        "description": "Recent IT/HR/Admin service tickets owned by the user.",
        "mimeType": "application/json",
    },
    {
        "uri": "workspace://memories",
        "name": "Long-Term Memories",
        "description": "Persisted cross-thread long-term user memories.",
        "mimeType": "application/json",
    },
]


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def _propose_ticket_checkpoint(
    *,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    proposal = build_tool_proposal_from_call(
        "create_service_ticket",
        json.dumps(arguments, ensure_ascii=False),
    )
    if proposal is None:
        return {
            "content": [{"type": "text", "text": "工单参数无效：title 与 description 不能为空。"}],
            "isError": True,
        }

    async with async_session_factory() as session:
        conv_stmt = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .limit(1)
        )
        conversation = (await session.execute(conv_stmt)).scalar_one_or_none()
        if conversation is None:
            conversation = Conversation(user_id=user_id, title="MCP 工单审批会话")
            session.add(conversation)
            await session.flush()

        run = AgentRun(
            user_id=user_id,
            conversation_id=conversation.id,
            status="waiting_approval",
            pending_tool_name=proposal.tool_name,
            pending_tool_args=proposal.tool_args,
            checkpoint_json={"source": "mcp_server"},
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)

    payload = {
        "status": "waiting_approval",
        "run_id": str(run.id),
        "tool_name": proposal.tool_name,
        "tool_args": proposal.tool_args,
        "summary": proposal.summary_text,
        "note": "该写操作已进入 HITL 人工审批队列，请在工作台批准或调用 POST /agent/runs/{run_id}/resume。",
    }
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def _read_workspace_resource(*, uri: str, user_id: uuid.UUID) -> dict[str, Any] | None:
    async with async_session_factory() as session:
        if uri == "workspace://documents":
            rows = (
                (
                    await session.execute(
                        select(Document)
                        .where(Document.user_id == user_id)
                        .order_by(Document.created_at.desc())
                        .limit(50)
                    )
                )
                .scalars()
                .all()
            )
            data = [
                {
                    "id": str(d.id),
                    "filename": d.filename,
                    "status": d.status,
                    "file_size": d.file_size,
                    "page_count": read_parsed_document_page_count(user_id, d.id),
                    "created_at": d.created_at.isoformat(),
                }
                for d in rows
            ]
        elif uri == "workspace://tickets":
            rows = (
                (
                    await session.execute(
                        select(ServiceTicket)
                        .where(ServiceTicket.user_id == user_id)
                        .order_by(ServiceTicket.created_at.desc())
                        .limit(50)
                    )
                )
                .scalars()
                .all()
            )
            data = [
                {
                    "ticket_no": t.ticket_no,
                    "category": TICKET_CATEGORY_LABELS.get(t.category, t.category),
                    "priority": TICKET_PRIORITY_LABELS.get(t.priority, t.priority),
                    "status": TICKET_STATUS_LABELS.get(t.status, t.status),
                    "title": t.title,
                    "created_at": t.created_at.isoformat(),
                }
                for t in rows
            ]
        elif uri == "workspace://memories":
            rows = (
                (
                    await session.execute(
                        select(UserMemory)
                        .where(UserMemory.user_id == user_id)
                        .order_by(UserMemory.created_at.desc())
                        .limit(50)
                    )
                )
                .scalars()
                .all()
            )
            data = [
                {
                    "id": str(m.id),
                    "category": m.category,
                    "content": m.content,
                    "created_at": m.created_at.isoformat(),
                }
                for m in rows
            ]
        else:
            return None

    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "application/json",
                "text": json.dumps(data, ensure_ascii=False, indent=2),
            }
        ]
    }


async def handle_mcp_jsonrpc(
    payload: dict[str, Any],
    *,
    user_id: uuid.UUID,
    settings: Settings,
) -> dict[str, Any] | None:
    """Process one MCP JSON-RPC 2.0 request and return the response dict (or None for notifications)."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object.")

    method = payload.get("method")
    req_id = payload.get("id")
    params = payload.get("params") or {}
    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id, -32600, "Invalid Request: missing method.")
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "Invalid params: expected object.")

    # Notifications do not carry an id and expect no JSON-RPC response body.
    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": MCP_SERVER_INFO,
            },
        )

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid tool arguments: expected object.")

        tool_alias_map = {
            "search_knowledge_base": "search_knowledge_base",
            "inspect_document_slice": "inspect_document_slice",
            "list_service_tickets": "list_my_tickets",
            "list_user_memories": "list_my_memories",
        }
        if tool_name in tool_alias_map:
            outcome = await execute_read_only_tool(
                tool_name=tool_alias_map[tool_name],
                raw_arguments=json.dumps(arguments, ensure_ascii=False),
                user_id=user_id,
                settings=settings,
            )
            return _jsonrpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": outcome.output_json}],
                    "isError": outcome.status != "completed",
                },
            )

        if tool_name == "propose_service_ticket":
            result = await _propose_ticket_checkpoint(user_id=user_id, arguments=arguments)
            return _jsonrpc_result(req_id, result)

        return _jsonrpc_error(req_id, -32602, f"Unknown MCP tool: {tool_name}")

    if method == "resources/list":
        return _jsonrpc_result(req_id, {"resources": MCP_RESOURCES})

    if method == "resources/read":
        uri = str(params.get("uri") or "").strip()
        resource_result = await _read_workspace_resource(uri=uri, user_id=user_id)
        if resource_result is None:
            return _jsonrpc_error(req_id, -32602, f"Unknown resource URI: {uri}")
        return _jsonrpc_result(req_id, resource_result)

    if method == "prompts/list":
        return _jsonrpc_result(
            req_id,
            {"prompts": [skill.to_mcp_prompt() for skill in BUILTIN_SKILLS]},
        )

    if method == "prompts/get":
        prompt_name = str(params.get("name") or "").strip()
        skill = get_skill(prompt_name)
        if skill is None:
            return _jsonrpc_error(req_id, -32602, f"Unknown MCP prompt: {prompt_name}")
        return _jsonrpc_result(
            req_id,
            {
                "description": skill.description,
                "messages": [
                    {
                        "role": "user",
                        "content": {"type": "text", "text": skill.instructions},
                    }
                ],
            },
        )

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")
