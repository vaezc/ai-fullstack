"""On-demand Agent Skills registry (progressive disclosure + Prefix-Cache friendly).

Instead of stuffing every task SOP into the static base System Prompt (which inflates
per-turn token cost and dilutes instruction following), task-specific guidance is kept
in compact named skills and either:
  1. Injected into the dynamic tail slot of `assemble_budgeted_context` (preserving
     byte-for-byte identity of `[system_prompt + summary + older_history]` for KV Cache),
  2. Loaded on demand by the ReAct agent via the read-only `load_skill` tool, or
  3. Exposed to external coding agents via MCP `prompts/list` and `prompts/get`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AgentSkill:
    name: str
    title: str
    description: str
    trigger_keywords: tuple[str, ...]
    instructions: str

    def to_mcp_prompt(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "arguments": [],
        }


BUILTIN_SKILLS: tuple[AgentSkill, ...] = (
    AgentSkill(
        name="document_slicing_sop",
        title="渐进式文档检索与切片精读规范",
        description="处理 PDF/制度手册/跨页表格或长文档问答时的两段式定位与按页切片精读 SOP。",
        trigger_keywords=(
            "第",
            "页",
            "表格",
            "跨页",
            "全文",
            "目录",
            "条款",
            "pdf",
            "手册",
            "附件",
            "切片",
        ),
        instructions=(
            "【Skill: document_slicing_sop】\n"
            "1. 优先调用 search_knowledge_base 定位最相关的 document_id 与 page_number。\n"
            "2. 若命中片段涉及跨页表格、截断条款或需要前后文，调用 inspect_document_slice"
            "（先 mode='outline' 扫页结构，再 mode='full' 精读 1–3 页；可用 block_types=['table'] 聚焦表格）。\n"
            "3. 严禁臆造未读取页码的数值或条款，引用时标注文件名与页码。"
        ),
    ),
    AgentSkill(
        name="service_ticket_triage",
        title="企业 IT/HR/行政工单分诊与 HITL 提单规范",
        description="处理工单查询、重复单排查与 HITL 审批提单的标准流程。",
        trigger_keywords=(
            "工单",
            "报修",
            "vpn",
            "蓝屏",
            "权限",
            "门禁",
            "在职证明",
            "报销",
            "年假",
            "审批",
        ),
        instructions=(
            "【Skill: service_ticket_triage】\n"
            "1. 提单或催办前先调用 list_my_tickets 核对是否已有同主题未结工单，避免重复派单。\n"
            "2. 确认需要新建工单时调用 create_service_ticket 触发 HITL 人工审批，不得伪造已提交结果。\n"
            "3. 工单 description 保持 1–3 句客观中文，严禁包含填空占位符或 [1]/[2] 引用角标。"
        ),
    ),
    AgentSkill(
        name="generative_ui_contract",
        title="交互式卡片（Generative UI）白名单协议",
        description="在合适场景输出 calculator/checklist/action_card/table 结构化 ui-widget 卡片的约束。",
        trigger_keywords=(
            "试算",
            "计算器",
            "清单",
            "步骤",
            "checklist",
            "对比表",
            "费用",
            "额度",
        ),
        instructions=(
            "【Skill: generative_ui_contract】\n"
            "1. 仅在差旅/费用试算、多步办理清单或快捷工单引导时输出 ```ui-widget JSON 块。\n"
            "2. 严格遵守白名单类型（calculator / checklist / action_card / table），严禁输出原始 HTML/script/iframe。"
        ),
    ),
)

_SKILLS_BY_NAME: dict[str, AgentSkill] = {skill.name: skill for skill in BUILTIN_SKILLS}


def list_available_skills() -> list[dict[str, str]]:
    return [
        {
            "name": skill.name,
            "title": skill.title,
            "description": skill.description,
        }
        for skill in BUILTIN_SKILLS
    ]


def get_skill(name: str) -> AgentSkill | None:
    return _SKILLS_BY_NAME.get((name or "").strip().lower())


def select_dynamic_skills(
    query: str,
    *,
    has_rag_chunks: bool = False,
    max_skills: int = 2,
) -> list[AgentSkill]:
    """Deterministically select up to `max_skills` relevant SOPs for the dynamic context tail."""
    lowered = (query or "").strip().lower()
    if not lowered:
        return []

    scored: list[tuple[int, AgentSkill]] = []
    for skill in BUILTIN_SKILLS:
        hits = sum(1 for kw in skill.trigger_keywords if kw in lowered)
        if skill.name == "document_slicing_sop" and has_rag_chunks and hits == 0:
            # Light boost only when user asks to read/verify details against recalled docs.
            if any(token in lowered for token in ("详细", "具体", "完整", "原文", "依据")):
                hits = 1
        if hits > 0:
            scored.append((hits, skill))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [skill for _, skill in scored[: max(1, max_skills)]]


def build_skills_context(skills: list[AgentSkill]) -> str:
    return "\n\n".join(skill.instructions for skill in skills)
