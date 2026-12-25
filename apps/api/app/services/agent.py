import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import async_session_factory
from app.models import ServiceTicket, UserMemory
from app.services.document_slicing import MAX_SLICE_PAGES, load_and_slice_document
from app.services.rag import RAGError, build_citation_preview, embed_texts, search_user_chunks
from app.services.skills import get_skill, list_available_skills


@dataclass(slots=True)
class RetrievedMemory:
    id: uuid.UUID
    category: str
    content: str
    score: float


@dataclass(slots=True)
class ToolProposal:
    tool_name: str
    tool_args: dict[str, Any]
    reason: str
    summary_text: str


@dataclass(slots=True)
class ToolExecutionResult:
    tool_name: str
    status: str
    summary: str
    output_json: str
    duration_ms: float
    citations: list[dict[str, Any]] = field(default_factory=list)


READ_ONLY_TOOL_NAMES = frozenset(
    {
        "search_knowledge_base",
        "inspect_document_slice",
        "load_skill",
        "list_my_tickets",
        "list_my_memories",
    }
)
HITL_WRITE_TOOL_NAMES = frozenset(
    {"save_user_memory", "save_knowledge_note", "create_service_ticket"}
)

TICKET_STATUS_LABELS = {
    "pending_approval": "待审批",
    "open": "待受理",
    "in_progress": "处理中",
    "resolved": "已解决",
    "rejected": "已驳回",
    "cancelled": "已取消",
}


_MEMORY_PATTERNS = [
    re.compile(
        r"^(?:(?:请|麻烦|可以|能不能|以后|帮我)\s*)*"
        r"(?:(?:记住|记一下|记下来)(?:到?(?:我的)?(?:长期)?记忆(?:里|中)?)?|"
        r"(?:保存|写入|存入)到?(?:我的)?(?:长期)?记忆(?:里|中)?)"
        r"[:：,\s]*(.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(r"^(?:please\s+)?remember(?:\s+that)?[:：\s]+(.+)$", re.IGNORECASE | re.DOTALL),
]

_NOTE_PATTERNS = [
    re.compile(
        r"^(?:(?:请|麻烦|可以|能不能|帮我)\s*)*"
        r"(?:保存到知识库|写入知识库|存入知识库)[:：,\s]*(.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
]

_TICKET_PATTERNS = [
    re.compile(
        r"^(?:(?:请|麻烦|可以|能不能|帮我|帮忙)\s*)*"
        r"(?:提(?:交|起)?|创建|新建|发起|开)\s*(?:一个|一份|张)?\s*"
        r"(?:(IT|HR|人事|行政)\s*)?(?:支持|服务|报修|申请|审批)?工单[:：,\s]*(.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
]

TICKET_CATEGORY_LABELS = {
    "it_support": "IT 支持",
    "hr_service": "HR 服务",
    "admin_request": "行政申请",
}

TICKET_PRIORITY_LABELS = {
    "low": "低",
    "normal": "普通",
    "high": "高",
    "urgent": "紧急",
}


def _infer_ticket_category(explicit: str | None, text: str) -> str:
    raw = (explicit or "").strip().lower()
    if raw in {"it", "it_support"}:
        return "it_support"
    if raw in {"hr", "人事", "hr_service"}:
        return "hr_service"
    if raw in {"行政", "admin", "admin_request"}:
        return "admin_request"
    lowered = text.lower()
    if any(kw in lowered for kw in ("年假", "请假", "病假", "报销", "社保", "工资", "证明", "入职", "离职", "hr", "人事")):
        return "hr_service"
    if any(kw in lowered for kw in ("工位", "门禁", "快递", "会议室", "办公用品", "印章", "行政")):
        return "admin_request"
    return "it_support"


def _infer_ticket_priority(text: str) -> str:
    lowered = text.lower()
    if any(kw in lowered for kw in ("紧急", "立刻", "马上", "瘫痪", "完全无法", "urgent")):
        return "urgent"
    if any(kw in lowered for kw in ("加急", "尽快", "无法连接", "故障", "报错", "蓝屏", "high")):
        return "high"
    return "normal"


def _derive_ticket_title(description: str) -> str:
    single_line = " ".join(description.split())
    first_clause = re.split(r"[。！？!?；;\n]", single_line, maxsplit=1)[0].strip()
    candidate = first_clause or single_line
    return candidate[:60] if len(candidate) <= 60 else f"{candidate[:58]}…"


READ_ONLY_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": (
                "【只读工具】按关键词或语义问题主动检索当前用户的个人/企业知识库（混合检索：pgvector + BM25 RRF）。"
                "当需要查询公司制度、报销标准、故障错误码或上传文档细节，且当前上下文尚未包含足够依据时调用。"
                "命中后会返回 document_id 与 page_number；若表格或条款跨页截断，可紧接着调用 inspect_document_slice 精读相邻页。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "精准的中文或中英文检索查询词。",
                    },
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 6,
                        "description": "返回最相关的切片条数，默认 3。",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_tickets",
            "description": (
                "【只读工具】查询当前用户已提交的 IT/HR/行政服务工单列表及最新处理状态。"
                "当用户询问历史工单进度、工单编号或决定是否需要新开/催办工单前调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": [
                            "pending_approval",
                            "open",
                            "in_progress",
                            "resolved",
                            "rejected",
                            "cancelled",
                        ],
                        "description": "可选，按工单状态筛选。",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "最多返回条数，默认 5。",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_memories",
            "description": (
                "【只读工具】检索当前用户的跨会话长期记忆（身份、偏好、长期项目背景）。"
                "当用户询问「你记得我什么」或需要主动核对历史偏好时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "可选，按语义主题筛选记忆；留空则返回最近记录。",
                    },
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "最多返回条数，默认 5。",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_document_slice",
            "description": (
                "【只读工具】按页码范围与版面层渐进式查看已解析文档（避免整篇文档塞爆上下文）。"
                f"支持两阶段查看：先用 mode='outline' 扫描每页块统计与摘要，再用 mode='full' 精读指定页（单次上限 {MAX_SLICE_PAGES} 页）。"
                "可通过 block_types=['table'] 或 ['formula'] 只提取表格/公式。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "description": "目标文档 UUID（来自 search_knowledge_base 命中结果或文档列表）。",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["outline", "full"],
                        "description": "outline 返回逐页目录与摘要；full 返回指定页码范围正文（默认 full）。",
                    },
                    "start_page": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "1-indexed 起始页码（mode='full' 时使用）。",
                    },
                    "end_page": {
                        "type": "integer",
                        "minimum": 1,
                        "description": f"1-indexed 结束页码（含，单次最多返回 {MAX_SLICE_PAGES} 页）。",
                    },
                    "block_types": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选版面块过滤，如 ['table', 'formula', 'text']。",
                    },
                    "content_layers": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["page_text", "page_image"]},
                        "description": "可选内容层，默认 ['page_text']。",
                    },
                },
                "required": ["document_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": (
                "【只读工具】按需加载任务级 SOP 规范（document_slicing_sop / service_ticket_triage / generative_ui_contract），"
                "或传空 name 获取可用 Skill 目录。仅在不确定某类任务流程或输出契约时按需调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "要加载的 Skill 名称；留空返回可用列表。",
                    }
                },
            },
        },
    },
]

HITL_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "save_user_memory",
            "description": (
                "当用户在自然对话中明确透露跨会话长期有效的个人身份、称呼、职业背景、"
                "长期回答风格或技术栈偏好时调用，用于发起人工审批后写入长期记忆。"
                "普通问答、一次性任务或已在长期记忆中存在的内容不要调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["preference", "profile", "fact"],
                        "description": "记忆分类：preference（回答偏好）、profile（身份/技术栈背景）、fact（长期事实）。",
                    },
                    "content": {
                        "type": "string",
                        "description": "提炼后的简洁中文长期记忆内容（不超过 200 字）。",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_knowledge_note",
            "description": (
                "仅当用户明确希望把某段笔记、规范或总结沉淀保存到个人知识库时调用。"
                "普通聊天不要调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "建议的 Markdown 文件名，例如 architecture-note.md。",
                    },
                    "content": {
                        "type": "string",
                        "description": "要存入知识库的完整 Markdown 文本内容。",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_service_ticket",
            "description": (
                "当员工明确要求提交 IT 支持、HR 人事服务或行政申请工单（如申请 VPN 权限、"
                "电脑报修、软件开通、开具在职证明、报销异常处理、门禁/工位申请等）时调用，"
                "用于生成结构化工单草稿并经员工人工复核批准后落库。"
                "纯制度咨询不要调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["it_support", "hr_service", "admin_request"],
                        "description": "工单分类：it_support（IT 支持）、hr_service（HR 服务）、admin_request（行政申请）。",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "urgent"],
                        "description": "优先级：low、normal、high、urgent。",
                    },
                    "title": {
                        "type": "string",
                        "description": "简明工单标题（不超过 30 字，直奔主题，如「申请开通公司 VPN 权限」）。",
                    },
                    "description": {
                        "type": "string",
                        "description": (
                            "用 1~3 句自然、简洁的中文客观描述员工实际诉求或故障现象，直接供 IT/HR 工程师阅读。"
                            "严禁出现任何填空占位符（如【请填写姓名】、【请填写部门】、【出差/居家办公】、[待补充]）；"
                            "严禁照抄公司制度条文或附带 [1]/[2] 等引用角标；未提及的信息直接省略，不要编造模板字段。"
                        ),
                    },
                },
                "required": ["title", "description"],
            },
        },
    },
]


def build_tool_proposal_from_call(tool_name: str, raw_arguments: str) -> ToolProposal | None:
    """Validate an LLM function-calling payload and convert it into a HITL ToolProposal."""
    try:
        parsed = json.loads(raw_arguments) if raw_arguments.strip() else {}
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None

    if tool_name == "save_user_memory":
        content = str(parsed.get("content") or "").strip()
        if not content:
            return None
        category = str(parsed.get("category") or "preference").strip()
        if category not in {"preference", "profile", "fact"}:
            category = "preference"
        return ToolProposal(
            tool_name="save_user_memory",
            tool_args={"category": category, "content": content[:500]},
            reason="模型语义识别到长期有效偏好/背景，写入跨会话长期记忆（user_memories）需经你审批。",
            summary_text=f"模型建议将以下内容写入你的长期记忆：「{content[:120]}」",
        )

    if tool_name == "save_knowledge_note":
        content = str(parsed.get("content") or "").strip()
        if not content:
            return None
        filename = str(parsed.get("filename") or "agent-note.md").strip()[:120] or "agent-note.md"
        return ToolProposal(
            tool_name="save_knowledge_note",
            tool_args={"filename": filename, "content": content[:4000]},
            reason="模型建议将内容切片并写入 pgvector 知识库（documents），持久化前需经你审批。",
            summary_text=f"模型建议将以下笔记写入知识库（{filename}）：「{content[:120]}」",
        )

    if tool_name == "create_service_ticket":
        raw_description = str(parsed.get("description") or parsed.get("content") or "").strip()
        description = re.sub(r"\s*\[\d+\]", "", raw_description).strip()
        title = str(parsed.get("title") or "").strip() or _derive_ticket_title(description)
        if not description:
            description = title
        if not title:
            return None
        category = _infer_ticket_category(str(parsed.get("category") or ""), f"{title} {description}")
        priority = str(parsed.get("priority") or "").strip().lower()
        if priority not in {"low", "normal", "high", "urgent"}:
            priority = _infer_ticket_priority(f"{title} {description}")
        cat_label = TICKET_CATEGORY_LABELS[category]
        pri_label = TICKET_PRIORITY_LABELS[priority]
        return ToolProposal(
            tool_name="create_service_ticket",
            tool_args={
                "category": category,
                "priority": priority,
                "title": title[:200],
                "description": description[:4000],
            },
            reason="提交企业内部服务工单（service_tickets）将触发人工受理流转，提交前请核对工单信息并确认。",
            summary_text=f"准备提交【{cat_label} · {pri_label}优先级】工单：「{title[:80]}」",
        )

    return None


def build_tool_proposal_from_calls(calls: list[tuple[str, str]]) -> ToolProposal | None:
    """Convert one or more LLM tool_calls into a single HITL ToolProposal (merging parallel memory writes)."""
    proposals = [
        prop
        for name, raw_args in calls
        if (prop := build_tool_proposal_from_call(name, raw_args)) is not None
    ]
    if not proposals:
        return None

    memory_proposals = [p for p in proposals if p.tool_name == "save_user_memory"]
    if len(memory_proposals) > 1:
        merged_content = "；".join(p.tool_args["content"] for p in memory_proposals)[:500]
        return ToolProposal(
            tool_name="save_user_memory",
            tool_args={"category": memory_proposals[0].tool_args["category"], "content": merged_content},
            reason="模型语义识别到长期有效偏好/背景，写入跨会话长期记忆（user_memories）需经你审批。",
            summary_text=f"模型建议将以下内容写入你的长期记忆：「{merged_content[:120]}」",
        )

    return proposals[0]


def detect_hitl_tool_proposal(user_text: str) -> ToolProposal | None:
    """Detect sensitive write-tool intents that require Human-in-the-Loop approval."""
    trimmed = user_text.strip()
    if not trimmed:
        return None

    for pattern in _MEMORY_PATTERNS:
        match = pattern.match(trimmed)
        if match:
            fact = match.group(1).strip()
            if fact:
                return ToolProposal(
                    tool_name="save_user_memory",
                    tool_args={"category": "preference", "content": fact[:500]},
                    reason="写入跨会话长期记忆（user_memories）属于持久化状态变更，已暂停并等待你的审批。",
                    summary_text=f"计划将以下内容写入你的长期记忆：「{fact[:120]}」",
                )

    for pattern in _NOTE_PATTERNS:
        match = pattern.match(trimmed)
        if match:
            note_body = match.group(1).strip()
            if note_body:
                return ToolProposal(
                    tool_name="save_knowledge_note",
                    tool_args={"filename": "agent-note.md", "content": note_body[:4000]},
                    reason="向 pgvector 知识库（documents）写入新文档属于持久化操作，已暂停并等待你的审批。",
                    summary_text=f"计划将以下笔记切片并写入知识库（agent-note.md）：「{note_body[:120]}」",
                )

    for pattern in _TICKET_PATTERNS:
        match = pattern.match(trimmed)
        if match:
            explicit_cat = match.group(1)
            ticket_desc = match.group(2).strip()
            if ticket_desc:
                category = _infer_ticket_category(explicit_cat, ticket_desc)
                priority = _infer_ticket_priority(ticket_desc)
                title = _derive_ticket_title(ticket_desc)
                cat_label = TICKET_CATEGORY_LABELS[category]
                pri_label = TICKET_PRIORITY_LABELS[priority]
                return ToolProposal(
                    tool_name="create_service_ticket",
                    tool_args={
                        "category": category,
                        "priority": priority,
                        "title": title[:200],
                        "description": ticket_desc[:4000],
                    },
                    reason="提交企业内部服务工单（service_tickets）属于正式业务单据写入，已暂停并等待你核对确认。",
                    summary_text=f"准备提交【{cat_label} · {pri_label}优先级】工单：「{title[:80]}」",
                )

    return None


async def search_user_memories(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    settings: Settings,
    top_k: int = 3,
) -> list[RetrievedMemory]:
    """Retrieve relevant cross-thread long-term memories for the user via pgvector."""
    trimmed = query.strip()
    if not trimmed:
        return []

    try:
        vectors, _provider = await embed_texts([trimmed], settings)
        query_vector = vectors[0]
    except RAGError:
        return []

    if any(query_vector):
        distance_expr = UserMemory.embedding.cosine_distance(query_vector)
        stmt = (
            select(
                UserMemory.id,
                UserMemory.category,
                UserMemory.content,
                distance_expr.label("distance"),
            )
            .where(
                UserMemory.user_id == user_id,
                UserMemory.embedding.is_not(None),
            )
            .order_by(distance_expr.asc(), UserMemory.created_at.desc())
            .limit(top_k)
        )
        rows = (await session.execute(stmt)).all()
        return [
            RetrievedMemory(
                id=row.id,
                category=row.category,
                content=row.content,
                score=round(max(0.0, 1.0 - float(row.distance or 1.0)), 4),
            )
            for row in rows
        ]

    fallback_stmt = (
        select(UserMemory)
        .where(UserMemory.user_id == user_id)
        .order_by(UserMemory.created_at.desc())
        .limit(top_k)
    )
    fallback_rows = (await session.execute(fallback_stmt)).scalars().all()
    return [
        RetrievedMemory(id=item.id, category=item.category, content=item.content, score=0.5)
        for item in fallback_rows
    ]


def build_memory_context(memories: list[RetrievedMemory]) -> str:
    """Format cross-thread long-term memories into a compact system prompt block."""
    lines = [f"- ({item.category}) {item.content}" for item in memories]
    return "\n".join(lines)


AGENT_TOOLS_SCHEMA: list[dict[str, Any]] = [*READ_ONLY_TOOLS_SCHEMA, *HITL_TOOLS_SCHEMA]


async def execute_read_only_tool(
    *,
    tool_name: str,
    raw_arguments: str,
    user_id: uuid.UUID,
    settings: Settings,
) -> ToolExecutionResult:
    """Execute a read-only agent tool in a short standalone DB session scoped strictly to user_id."""
    started = time.perf_counter()
    try:
        args = json.loads(raw_arguments) if raw_arguments.strip() else {}
        if not isinstance(args, dict):
            args = {}
    except json.JSONDecodeError:
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        return ToolExecutionResult(
            tool_name=tool_name,
            status="error",
            summary="工具参数 JSON 解析失败",
            output_json=json.dumps({"error": "invalid_json_arguments"}, ensure_ascii=False),
            duration_ms=elapsed,
        )

    try:
        async with async_session_factory() as tool_session:
            if tool_name == "search_knowledge_base":
                query = str(args.get("query") or "").strip()
                top_k = max(1, min(6, int(args.get("top_k") or settings.rag_top_k)))
                if not query:
                    elapsed = round((time.perf_counter() - started) * 1000, 1)
                    return ToolExecutionResult(
                        tool_name=tool_name,
                        status="completed",
                        summary="检索词为空，未返回切片",
                        output_json=json.dumps({"hits": []}, ensure_ascii=False),
                        duration_ms=elapsed,
                    )
                chunks, provider = await search_user_chunks(
                    session=tool_session,
                    user_id=user_id,
                    query=query,
                    settings=settings,
                    top_k=top_k,
                )
                citations = [
                    {
                        "chunk_id": str(c.chunk_id),
                        "document_id": str(c.document_id),
                        "filename": c.filename,
                        "chunk_index": c.chunk_index,
                        "score": c.score,
                        "preview": build_citation_preview(c),
                        "page_number": c.page_number,
                        "block_type": c.block_type,
                        "bbox": c.bbox,
                        "vector_score": c.vector_score,
                        "lexical_score": c.lexical_score,
                        "vector_rank": c.vector_rank,
                        "lexical_rank": c.lexical_rank,
                        "retrieval_mode": c.retrieval_mode,
                    }
                    for c in chunks
                ]
                payload = {
                    "query": query,
                    "retrieval_mode": settings.rag_retrieval_mode,
                    "embedding_provider": provider,
                    "hits": [
                        {
                            "document_id": str(c.document_id),
                            "filename": c.filename,
                            "page_number": c.page_number,
                            "block_type": c.block_type,
                            "score": c.score,
                            "content": c.content,
                        }
                        for c in chunks
                    ],
                }
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                summary = (
                    f"命中 {len(chunks)} 条知识库切片（{chunks[0].filename} 等）"
                    if chunks
                    else "知识库中暂未命中相关片段"
                )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="completed",
                    summary=summary,
                    output_json=json.dumps(payload, ensure_ascii=False),
                    duration_ms=elapsed,
                    citations=citations,
                )

            if tool_name == "list_my_tickets":
                status_filter = str(args.get("status") or "").strip().lower()
                limit = max(1, min(10, int(args.get("limit") or 5)))
                stmt = select(ServiceTicket).where(ServiceTicket.user_id == user_id)
                if status_filter in {
                    "pending_approval",
                    "open",
                    "in_progress",
                    "resolved",
                    "rejected",
                    "cancelled",
                }:
                    stmt = stmt.where(ServiceTicket.status == status_filter)
                stmt = stmt.order_by(ServiceTicket.created_at.desc()).limit(limit)
                tickets = (await tool_session.execute(stmt)).scalars().all()
                payload = {
                    "count": len(tickets),
                    "tickets": [
                        {
                            "ticket_no": t.ticket_no,
                            "category": TICKET_CATEGORY_LABELS.get(t.category, t.category),
                            "priority": TICKET_PRIORITY_LABELS.get(t.priority, t.priority),
                            "status": TICKET_STATUS_LABELS.get(t.status, t.status),
                            "status_code": t.status,
                            "title": t.title,
                            "description": t.description[:240],
                            "created_at": t.created_at.isoformat(),
                        }
                        for t in tickets
                    ],
                }
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                summary = (
                    f"查到 {len(tickets)} 条历史工单（最新：{tickets[0].ticket_no}）"
                    if tickets
                    else "当前账号暂无服务工单记录"
                )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="completed",
                    summary=summary,
                    output_json=json.dumps(payload, ensure_ascii=False),
                    duration_ms=elapsed,
                )

            if tool_name == "list_my_memories":
                query = str(args.get("query") or "").strip()
                top_k = max(1, min(10, int(args.get("top_k") or 5)))
                if query:
                    memories = await search_user_memories(
                        session=tool_session,
                        user_id=user_id,
                        query=query,
                        settings=settings,
                        top_k=top_k,
                    )
                    items = [
                        {"category": m.category, "content": m.content, "score": m.score}
                        for m in memories
                    ]
                else:
                    stmt = (
                        select(UserMemory)
                        .where(UserMemory.user_id == user_id)
                        .order_by(UserMemory.created_at.desc())
                        .limit(top_k)
                    )
                    rows = (await tool_session.execute(stmt)).scalars().all()
                    items = [{"category": m.category, "content": m.content} for m in rows]
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                summary = f"读取到 {len(items)} 条长期记忆" if items else "当前暂无长期记忆条目"
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="completed",
                    summary=summary,
                    output_json=json.dumps({"count": len(items), "memories": items}, ensure_ascii=False),
                    duration_ms=elapsed,
                )

            if tool_name == "inspect_document_slice":
                document_id = str(args.get("document_id") or "").strip()
                mode = str(args.get("mode") or "full").strip().lower()
                raw_start = args.get("start_page")
                raw_end = args.get("end_page")
                start_page = int(raw_start) if raw_start is not None else None
                end_page = int(raw_end) if raw_end is not None else None
                block_types = args.get("block_types") if isinstance(args.get("block_types"), list) else None
                content_layers = (
                    args.get("content_layers") if isinstance(args.get("content_layers"), list) else None
                )
                sliced, err_code = await load_and_slice_document(
                    session=tool_session,
                    user_id=user_id,
                    document_id=document_id,
                    start_page=start_page,
                    end_page=end_page,
                    block_types=block_types,
                    mode=mode,
                    content_layers=content_layers,
                )
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                if err_code is not None or sliced is None:
                    return ToolExecutionResult(
                        tool_name=tool_name,
                        status="error",
                        summary=f"文档切片读取失败：{err_code}",
                        output_json=json.dumps({"error": err_code or "slice_failed"}, ensure_ascii=False),
                        duration_ms=elapsed,
                    )
                if sliced["mode"] == "outline":
                    summary = (
                        f"已扫描《{sliced['filename']}》共 {sliced['total_pages']} 页目录"
                        f"（节省 {sliced['token_savings_pct']}% token）"
                    )
                else:
                    r = sliced.get("returned_range") or []
                    range_label = f"P{r[0]}-P{r[1]}" if len(r) == 2 else "空范围"
                    summary = (
                        f"已切片精读《{sliced['filename']}》{range_label}/{sliced['total_pages']} 页"
                        f"（节省 {sliced['token_savings_pct']}% token）"
                    )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="completed",
                    summary=summary,
                    output_json=json.dumps(sliced, ensure_ascii=False),
                    duration_ms=elapsed,
                )

            if tool_name == "load_skill":
                skill_name = str(args.get("name") or "").strip()
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                if not skill_name:
                    catalog = list_available_skills()
                    return ToolExecutionResult(
                        tool_name=tool_name,
                        status="completed",
                        summary=f"返回 {len(catalog)} 个可用 Skill 目录",
                        output_json=json.dumps({"skills": catalog}, ensure_ascii=False),
                        duration_ms=elapsed,
                    )
                skill = get_skill(skill_name)
                if skill is None:
                    return ToolExecutionResult(
                        tool_name=tool_name,
                        status="error",
                        summary=f"未找到 Skill：{skill_name}",
                        output_json=json.dumps(
                            {
                                "error": f"unknown_skill:{skill_name}",
                                "available": [s["name"] for s in list_available_skills()],
                            },
                            ensure_ascii=False,
                        ),
                        duration_ms=elapsed,
                    )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="completed",
                    summary=f"已按需加载 Skill：{skill.name}",
                    output_json=json.dumps(
                        {
                            "name": skill.name,
                            "title": skill.title,
                            "instructions": skill.instructions,
                        },
                        ensure_ascii=False,
                    ),
                    duration_ms=elapsed,
                )

    except Exception as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        return ToolExecutionResult(
            tool_name=tool_name,
            status="error",
            summary=f"只读工具执行异常：{exc.__class__.__name__}",
            output_json=json.dumps({"error": str(exc)[:200]}, ensure_ascii=False),
            duration_ms=elapsed,
        )

    elapsed = round((time.perf_counter() - started) * 1000, 1)
    return ToolExecutionResult(
        tool_name=tool_name,
        status="error",
        summary=f"未知只读工具：{tool_name}",
        output_json=json.dumps({"error": f"unknown_tool:{tool_name}"}, ensure_ascii=False),
        duration_ms=elapsed,
    )
