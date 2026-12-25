---
name: ai-workspace
description: Operating SOP for external coding agents connected to the AI Workspace MCP Server (`ai-workspace-mcp`). Covers two-stage document slicing, hybrid RAG lookup, and HITL ticket proposals.
---

# AI Workspace MCP Agent Skill

When connected to `ai-workspace-mcp` (via Streamable HTTP `POST /mcp` or stdio `python -m app.mcp_server`), follow this minimal-token, safe workflow:

## 1. Two-Stage Document Inspection (Avoid Full-Doc Stuffing)
1. Read `workspace://documents` to list available documents (with `id`, `filename`, `status`, and `page_count`).
2. Call `search_knowledge_base(query, top_k=3)` first to locate relevant `document_id` and `page_number`.
3. If a table, policy clause, or footnote is truncated across pages, call `inspect_document_slice`:
   - Start with `mode="outline"` for unfamiliar multi-page PDFs to see per-page block counts and short previews.
   - Then call `mode="full"` with a narrow `start_page..end_page` window (hard-capped at 5 pages per call) and optional `block_types=["table"]` to inspect only what you need.

## 2. Service Tickets & HITL Safety Boundary
1. Before opening a ticket, call `list_service_tickets` to check for existing open requests.
2. All ticket writes MUST go through `propose_service_ticket`, which creates a durable `waiting_approval` checkpoint for human confirmation in AI Workspace. Never claim a ticket is already committed before human approval.

## 3. On-Demand Prompts
- Use MCP `prompts/list` and `prompts/get` to fetch up-to-date server-side SOPs (`document_slicing_sop`, `service_ticket_triage`, `generative_ui_contract`) instead of hardcoding rules in your local prompt.
