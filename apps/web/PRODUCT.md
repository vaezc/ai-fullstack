# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are knowledge workers and developers who use an AI assistant daily to ask questions, organize work, query personal documents, and carry persistent communication preferences across conversations.

A secondary audience is engineers and architecture reviewers inspecting the underlying full-stack architecture (auth, rate limiting, SSE streaming, RAG citations, HITL checkpoints, and token usage) via an explicit opt-in Developer Mode.

## Product Purpose

Provide a calm, mature AI knowledge and conversation workspace (`AI Workspace`) where users can chat naturally with an LLM, ground answers in their private Markdown/TXT knowledge base, and manage cross-thread personal memories—without exposing internal engineering jargon in the default experience.

Success means:
- The default interface feels like a finished consumer/productivity product (clean hierarchy, readable typography, low visual noise).
- Users can upload documents, toggle knowledge-base retrieval, approve memory saves in plain language, and manage saved memories effortlessly.
- Switching on Developer Mode reveals full request traces, health status, token usage, raw HITL tool metadata, and a pgvector recall debug workbench without polluting the default user view.

## Positioning

Unlike generic chat wrappers or developer-only playgrounds, AI Workspace enforces strict separation between its default user-facing workspace and an opt-in Developer Mode—delivering both a focused daily productivity tool and a transparent full-stack observability showcase in one application.

## Operating Context

- Desktop-first web application (`Next.js App Router` + `@ui-sdk/react` + custom CSS tokens) supporting light, dark, and system color schemes, with bounded-height responsive support on narrow viewports.
- Core user workflows:
  1. Start or switch conversations, stream replies, stop mid-stream, and review collapsed document citations.
  2. Upload or paste `.md`/`.txt` files in the Knowledge Base tab and manage indexed documents.
  3. View, add, or delete persistent cross-thread preferences in the dedicated Memory tab, or confirm natural-language memory save prompts inline during chat.
  4. Toggle Developer Mode from the sidebar footer when debugging or demonstrating backend traces and vector recall.

## Capabilities and Constraints

- Confirmed views: `对话` (Chat), `知识库` (Knowledge Base), `记忆` (Memory), plus modal Login/Register dialogs and a slide-over Dev Inspector drawer (Developer Mode only).
- Language: Simplified Chinese UI copy throughout; English kept only for model names, file names, and Developer Mode technical identifiers.
- Strict separation rule: No engineering jargon (`SSE`, `pgvector`, `HNSW`, `HITL`, `PostgreSQL`, `Cookie`, token counts, or raw tool names like `save_user_memory`) may appear in default User Mode.
- Auth & data isolation: Accounts use email/password authentication; conversations, documents, and memories are strictly scoped per user and reset cleanly on account switch.
- UI primitives are built on `@ui-sdk/react` and `@ui-sdk/core/web.css`; custom styles must explicitly override default slot heights/wrapping where multiline cards or inputs are needed.
- Undecided / deferred: Rich Markdown + code block rendering with copy buttons in chat messages.

## Brand Commitments

- Working product name: `AI Workspace` (`知识与对话工作台`).
- Supports Light, Dark, and System themes via semantic CSS custom properties (`data-color-scheme`).

## Evidence on Hand

- Running local full-stack app at `http://localhost:3000` (frontend) + `http://localhost:8000` (FastAPI + PostgreSQL/pgvector + Redis + Ollama `embeddinggemma-2` + DeepSeek).
- Verified 15/15 frontend unit tests (`apps/web/src/test/page.test.tsx`) and 26/26 backend tests (`apps/api/tests`).
- User-reported visual rough edges to inspect: sidebar list left-indentation alignment, always-visible delete `×` icons, weak active-tab contrast in dark mode, and dense message bubble chrome/spacing.

## Product Principles

1. **User-first by default**: Every default pixel serves reading, writing, and organizing knowledge; observability belongs strictly behind Developer Mode.
2. **Calm, scannable hierarchy**: Prioritize breathing room, crisp alignment, and restrained contrast over boxed-in chrome.
3. **Plain-language agency**: Sensitive actions (saving memories or knowledge notes) explain intent in natural language with clear confirm/dismiss controls.
4. **Honest state feedback**: Streaming, stopped, empty, loading, and error states are immediately legible without technical stack traces.
5. **Safe streaming Generative UI**: Interactive widgets (`comparison_table`, `checklist`, `calculator`, `action_card`) stream incrementally via `ui_patch` over a strict client whitelist, preserve local user selections across updates, and route write actions through HITL confirmation.
