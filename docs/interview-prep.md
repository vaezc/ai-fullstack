# AI Workspace（ai-fullstack）面试回顾与项目复盘指南

本文档用于面试前快速回顾项目架构、核心工程决策、高频深挖问题与现场演示路径。所有描述均对应本仓库真实代码与实测数据。

---

## 1. 30 秒 / 2 分钟项目介绍话术

### 30 秒电梯版
> 我做了一个面向生产实践的 AI 全栈应用 **AI Workspace**（`Next.js + FastAPI + PostgreSQL/pgvector + Redis + 独立 PaddleOCR 服务`）。它不是简单的套壳聊天页，而是把**日常可用的产品工作台**（SSE 流式对话、PDF/图片多模态知识库 RAG、跨会话长期记忆、人机协同断点审批）和**一键切换的 Developer Mode 全栈观测抽屉**（请求链路、SQL 时间线、Token 账单、`pgvector` 召回调试）做进了同一个应用，并完成了生产容器化、独立质量审查修复和端到端压测验收。

### 2 分钟展开版（建议按“产品 → 核心链路 → 工程闭环”讲）
1. **产品差异化**：默认 User Mode 屏蔽所有技术黑话，面向真实知识工作流；侧边栏打开 Developer Mode 即可实时展示底层链路与向量召回分数，兼顾用户体验与架构透明。
2. **四条核心后端链路**：
   - **流式对话**：OpenAI 兼容接口 + SSE 流式输出 + 两段式短事务落盘，避免长流占死数据库连接池；删会话不丢 Token 用量账单。
   - **多模态 RAG**：支持 Markdown/TXT 与 PDF/PNG/JPEG（最大 20 MiB / 30 页），拆分独立 PaddleOCR 解析服务 + 持久化异步 `document_worker` + `pgvector` HNSW 检索，回答附带页码引用并支持直跳原文件 `#page=N`。
   - **Persistent Agent**：`pgvector` 跨会话长期记忆 + 后台记忆整合（ADD/UPDATE/DELETE/NOOP 裁决 + Eval 套件）+ HITL 断点审批（`event: interrupt` 挂起释放连接，批准后带数据库行锁原子恢复）。
   - **安全与生产交付**：JWT + `HttpOnly` Cookie 鉴权、Redis Lua 原子限流、Nginx 反代 SSE 关缓冲、多阶段 Docker 镜像与冷启动 E2E/压测脚本。
3. **质量闭环**：做过一轮独立质量审查，修复了 10 项安全/一致性/UX 问题（如 XFF 伪造绕过登录限流、并发审批重复写入、跨账号草稿残留），并在生产容器栈上完成了 E2E、OCR 全链路和并发压测验证。

---

## 2. 核心架构与关键文件速查

| 模块 | 关键文件 | 核心职责 |
| --- | --- | --- |
| 前端工作台 | `apps/web/src/components/workspace/workspace-shell.tsx` | User Mode / Developer Mode 切换、全局会话/知识库/记忆状态与账号隔离重置 |
| 开发者抽屉 | `apps/web/src/components/dev/dev-inspector-drawer.tsx` | 展示 `/health/ready`、`request_id`、SQL 时间线、Token 用量与 `pgvector` 召回调试 |
| 鉴权与限流 | `apps/api/app/routers/auth.py`、`apps/api/app/core/rate_limit.py` | JWT（Bearer 优先）+ `HttpOnly` Cookie、Argon2 哈希、Redis Lua 原子固定窗口限流 |
| SSE 流式对话 | `apps/api/app/routers/chat.py`、`apps/api/app/services/llm.py` | 两段式短事务落盘、`X-Accel-Buffering: no`、中断生成、真实 Token 记账 |
| 多模态 RAG | `apps/api/app/routers/documents.py`、`apps/api/app/services/rag.py`、`apps/api/app/document_worker.py` | 分块/向量化、`pgvector` HNSW 检索、异步状态机（`pending → processing → ready/failed`）、租约恢复 |
| 独立 OCR 服务 | `apps/parser/server.py`、`apps/parser/Dockerfile` | PaddleOCR PP-StructureV3 按页解析、表格整体切片、受监督子进程硬超时回收 |
| 长期记忆与 HITL | `apps/api/app/services/agent.py`、`apps/api/app/services/memory_writer.py`、`apps/api/app/routers/agent.py` | ReAct 多步循环（只读工具自动执行 + 写操作 HITL 行锁恢复）、跨会话记忆召回与后台裁决 |
| 上下文预算 & Hybrid RAG | `apps/api/app/services/context_budget.py`、`apps/api/app/services/rag.py`、`apps/api/evals/run_rag_eval.py` | 优先级 Token 预算动态裁剪、PG 原生 Hybrid Search（pgvector + BM25 RRF + 可插拔 Rerank）与 RAG Eval |
| 标准 MCP Server | `apps/api/app/services/mcp_protocol.py`、`apps/api/app/routers/mcp.py`、`apps/api/app/mcp_server.py` | JSON-RPC 2.0 MCP 协议（`2025-03-26`），同时提供 Streamable HTTP (`POST /mcp`) 与本地 Stdio 模式 |
| 流式 Generative UI | `apps/api/app/services/ui_compiler.py`、`apps/web/src/components/workspace/generative-ui-renderer.tsx` | 借鉴 OpenAI Intelligent UI：服务端半截 JSON 自动闭合流式编译（`event: ui_patch`）+ 端侧白名单原语与状态保持 |
| 三件套 Eval 评测 | `apps/api/evals/run_memory_eval.py`、`run_rag_eval.py`、`run_agent_eval.py` | 长期记忆整合（16/16）+ Hybrid RAG Recall@3/MRR（16 题）+ Agent 工具路由与 UI 编译（12/12） |
| 生产编排与反代 | `docker-compose.prod.yml`、`infra/nginx/nginx.conf` | 7 容器编排、非 root 镜像、共享卷隔离、Nginx SSE 关缓冲与 21 MiB 上传上限 |

---

## 3. 高频面试深挖 Q&A

### Q1：SSE 流式对话怎么避免拖垮数据库连接池？Nginx 反代 SSE 有什么坑？
- **两段式短事务落盘**（`apps/api/app/routers/chat.py`）：
  1. 流开始前：短事务写入用户消息并立即释放 DB 连接；
  2. 流式推字期间：纯异步流式调用 LLM，**不持有数据库连接**；
  3. 流结束或客户端中断后：新开短事务写入助手回复、引用元数据和 `token_usage_logs`；若落盘失败，显式发送 SSE `error` 事件而不是伪装正常 `done`。
- **Nginx SSE 关缓冲**（`infra/nginx/nginx.conf` + `chat.py`）：
  - 后端响应头带 `X-Accel-Buffering: no`；
  - Nginx 配置 `proxy_http_version 1.1`、`proxy_set_header Connection ""`、`proxy_buffering off`、`proxy_cache off`、`gzip off`、`proxy_read_timeout 300s`，确保浏览器逐 token 实时渲染而不是整包卡顿。

### Q2：鉴权和限流怎么设计？Redis 挂了怎么办？登录限流怎么防伪造 IP？
- **双通道鉴权**：`Authorization: Bearer` 优先 + `HttpOnly` Cookie（`SameSite=Lax`），非开发环境启动时强制校验 `JWT_SECRET` 长度 ≥ 32 字符。
- **Redis Lua 原子限流**（`apps/api/app/core/rate_limit.py`）：
  - 用 Lua 脚本保证计数递增与过期时间设置的原子性，正常响应带 `X-RateLimit-Limit / Remaining / Reset`，超限返回 `429` 与 `Retry-After`。
  - **高可用降级**：Redis 不可用时采取 **fail-open** 放行并在 trace 中记录降级，避免缓存故障导致全站不可用。
- **防 XFF 伪造**：审查阶段发现攻击者可通过伪造 `X-Forwarded-For` 绕过登录 IP 限流，已在生产 Nginx 层覆写转发头，避免信任客户端伪造头。

### Q3：HITL（人机协同审批）怎么实现挂起恢复和防并发重复执行？
- **断点持久化**：识别到敏感写入意图（如「记住：…」「保存到知识库：…」）时，把待执行意图写入 `agent_runs` 表，向前端推送 `event: interrupt` 并释放连接。
- **并发防重入**：`POST /agent/runs/{id}/resume` 在数据库事务中对 `agent_runs` 记录加行锁（`SELECT ... FOR UPDATE`），已进入终态的审批直接返回 `409 Conflict`，杜绝双击或并发请求造成的重复写入。
- **前后端状态一致**：批准/拒绝时在同一事务中同步更新原 `interrupt` 消息的 `metadata_json` 终态，刷新页面后审批卡片不会退回“待审批”状态。

### Q4：PDF/图片解析为什么做成独立服务 + 异步 Worker？模型推理卡死怎么兜底？
- **为什么解耦**：OCR（PaddleOCR + CPU 推理）重 CPU、重内存且耗时几十秒，绝不能阻塞 FastAPI 主事件循环。
- **异步状态机与恢复**（`apps/api/app/document_worker.py`）：上传接口落盘原文件并写数据库 `pending` 后立即返回 `202`；独立 worker 轮询认领任务（`pending → processing → ready/failed`），支持失败重试、进程重启后的过期租约恢复，以及删除处理中任务时的防复活校验。
- **硬超时进程隔离**（`apps/parser/server.py`）：Python HTTP 超时无法中止底层 C++/CPU 推理。解析服务将推理放进**受监督子进程**，超时后直接终止子进程并在下次请求自动重建，避免单份坏文档堵死整个解析服务。

### Q5：长期记忆怎么防止越存越乱？怎么量化质量？
- **后台整合**（`apps/api/app/services/memory_writer.py`）：对话后异步提取候选记忆，结合已有相似记忆做 `ADD / UPDATE / DELETE / NOOP` 裁决，避免重复或矛盾记忆无限膨胀。
- **可复现评测**（`apps/api/evals/`）：维护 `memory_golden.json` 黄金集与 `baseline.json`，通过 `run_memory_eval.py` 自动化评测记忆提取与整合的准确率回归。

### Q6：多用户隔离和账单审计怎么保障？
- **全链路隔离**：所有会话、消息、文档、记忆、审批均按 `user_id` 过滤，跨用户访问/删除返回 `404`（避免暴露资源存在性）；前端切换账号时以用户 ID 为 key 重挂载状态组件，杜绝前一账号草稿残留。
- **账单留存**：`token_usage_logs` 的 `conversation_id` / `message_id` 外键使用 `ondelete="SET NULL"`（`apps/api/app/models/chat.py`），用户删除历史会话后，Token 用量账单依然完整保留。

### Q7：你在这个项目里实际踩过哪些生产坑？怎么排查和修复的？
挑 2–3 个真实案例讲，极能体现工程成熟度：
1. **非 root 容器的 PaddleX 缓存权限坑**：`apps/parser/Dockerfile` 切到 `USER parser` 后未显式设置 `HOME` 与 `PADDLE_PDX_CACHE_HOME`，导致 PaddleX 默认回落到不可写的 `/root/.paddlex` 且绕过 `parser_models` 挂载卷；通过显式声明两个环境变量修复并验证 1.1G 模型落盘卷内。
2. **冷缓存首次下载 OCR 模型触发超时**：容器首次空卷拉取 11 个 PP-StructureV3 子模型超过原 240s/300s 推理超时，导致 `504`；排查确认后区分冷缓存等待并调优默认超时，使模型完整持久化后后续解析稳定在 18–51 秒。
3. **开发 Compose 与生产 Compose 互踩**：两份 compose 默认共享项目名且开发配置固定了 `container_name`，跑开发测试时意外替换了生产 `postgres`/`redis`；通过为开发配置独立设置 `name: ai-fullstack-dev` 并移除固定容器名彻底隔离。

---

## 4. 可直接引用的真实量化数据

以下数据均来自本仓库实测验收（见 `docs/archive/` 与本地生产栈实跑）：
- **生产栈冷启动 E2E**（`scripts/e2e_smoke.py`，经 Nginx `:8080`）：**7/7 项全部通过**（前端、探活、鉴权、RAG、SSE、HITL、跨用户隔离、账单留存）。
- **并发与限流压测**（`scripts/load_test.py`）：
  - `GET /api/health/ready`（50 请求 / 10 并发）：**501.6 req/s**，`P50 = 11.8 ms`，`P95 = 41.6 ms`，`200 OK` 100%。
  - 并发 SSE 流式对话：4/4 全部正常完成，无断流。
  - Redis 限流探测：精准在配额耗尽后返回 `429` 与 `Retry-After`。
- **容器内真实 OCR 全链路**（`scripts/document_smoke.py`）：
  - 扫描 PDF（2 页）：51.29s → 6 chunks，第 1/2 页命中，原文件逐字节一致。
  - 表格 PDF（1 页）：30.19s → 3 chunks，表格整体命中，原文件逐字节一致。
  - PNG 截图：18.09s → 3 chunks，第 1 页命中，原文件逐字节一致。
- **自动化测试基线**：后端 `pytest` **36 passed** + 解析器 **3 passed** + 前端 Vitest **23 passed** + `tsc --noEmit` 0 error。

---

## 5. 5 分钟现场演示 Checklist

### 演示前 1 分钟检查
- [ ] 确认生产栈已启动：`http://localhost:8080` 可打开，`docker compose -f docker-compose.prod.yml ps` 7 个容器全健康。
- [ ] 提前注册好 1 个演示账号，并预先上传解析好 1–2 份 PDF/表格文档（避免现场等 CPU OCR 冷场）。
- [ ] 若要演示真实语义召回，确保 `ollama` 已启动且 `EMBEDDING_API_BASE=http://host.docker.internal:11434/v1`。

### 演示顺序（先产品，后工程）
1. **User Mode 对话（1 min）**：发一个普通问题，展示流式打字机效果、Markdown 渲染和中途停止生成。
2. **多模态 RAG 与页码跳转（1.5 min）**：切到「知识库」展示已就绪的 PDF/表格文档（可现场传一份小 Markdown/PNG），回到对话提问文档里的表格数字，展开引用展示页码并点击直接打开原 PDF 对应页。
3. **Persistent Agent 与 HITL（1 min）**：发送「记住：我偏好先给结论再给理由」，演示内联审批卡片点「批准执行」→ 新建会话验证跨会话记忆生效 → 在「记忆」页展示持久化条目。
4. **切开 Developer Mode 秀架构（1.5 min）**：打开侧边栏底部「开发者模式」→ 唤出链路调试抽屉展示 `/health/ready`、`request_id`、SQL 时间线与 Token 用量 → 在知识库展示 `pgvector` Top-K 相似度召回调试。
