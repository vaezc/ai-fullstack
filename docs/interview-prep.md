# AI Workspace（ai-fullstack）AI Agent 方向面试回顾与深挖指南

本文档对齐「AI Agent 全栈工程师」简历定位，用于面试前快速回顾项目架构、核心 Agent/RAG/UI/MCP/Eval 工程决策、量化数据口径、高频深挖问题与 5 分钟现场演示路径。所有描述均对应本仓库真实代码与实测数据。

---

## 1. 30 秒 / 2 分钟项目介绍话术

### 30 秒电梯版
> 我做了一个面向企业内部落地的 **AI Agent 全栈工作台（AI Workspace）**，业务场景是**企业内部 IT/HR 自助服务台**，技术栈为 `Next.js 15 + TypeScript + FastAPI + SQLAlchemy 2.0 Async + PostgreSQL/pgvector + Redis + 独立 PaddleOCR 服务`。它不只是套壳聊天页，而是把 **ReAct 读写分离编排 + 持久化 HITL 工单审批**、**流式 Generative UI 编译器**、**Hybrid RAG（pgvector + BM25 RRF）+ 多模态 OCR**、**Token 预算动态裁剪**、**标准 MCP Server** 以及 **三件套 Eval 评测**做成了一个完整的生产闭环，同时提供一键切换的 Developer Mode 全栈观测抽屉，已部署到公有云支持随时演示。

### 2 分钟展开版（按“业务闭环 → Agent 核心能力 → 工程与评测底座”讲）
1. **业务定位与差异化**：聚焦企业内部 IT/HR 制度问答与自助提单（VPN 开通、差旅报销、设备报修）。默认 User Mode 屏蔽技术黑话；开发环境可切开 Developer Mode 实时查看请求链路、SQL 时间线、Token 预算与向量召回分。
2. **四大核心 Agent 能力**：
   - **ReAct 多步编排 + HITL 写保护**：只读工具（查知识库、查工单、查长期记忆）自动循环执行；写操作（记长期记忆、存知识笔记、提服务工单）强制落 `agent_runs` 断点表推 `event: interrupt` 并释放连接，用户批准后通过 `SELECT ... FOR UPDATE` 行锁防重入原子落库（生成 `TK-YYYYMMDD-XXXX` 工单）。
   - **流式 Generative UI 编译器**：借鉴 OpenAI Intelligent UI，只允许 4 类设计系统白名单原语（`comparison_table` / `checklist` / `calculator` / `action_card`），零 `eval`、零原始 HTML；服务端对大模型吐一半的 JSON 做 LIFO 自动闭合与增量 diff，实时推送 `event: ui_patch` 给前端渐进渲染并保持交互状态。
   - **Hybrid RAG + 多模态 OCR + Context Budget**：PG 原生 `pgvector` HNSW（768 维按 `user_id` 隔离）融合词法/BM25 检索并用 RRF（`k=60`）合并，预留可插拔 Rerank；PDF/图片交由独立 PaddleOCR 服务 + 受监督子进程硬超时隔离；上下文组装按 5 级优先级动态裁剪 Token 预算。
   - **标准 MCP Server**：实现 MCP `2025-03-26` JSON-RPC 2.0，一套分发层同时支持 **Streamable HTTP（`POST /mcp`）** 与 **本地 Stdio**，让外部 Agent（如 Claude/Cursor）可直接复用本平台的检索、工单与 HITL 提单能力。
3. **工程与质量闭环**：SSE 两段式短事务不占 DB 连接池、Redis Lua 原子限流 + 四重 LLM 防刷、三件套自动化 Eval 回归（Memory / RAG / Agent+UI）、7 容器 Docker 生产栈压测与云端（Vercel + Render + Neon + Upstash）公网交付。

### 职业叙事桥梁（必问：为什么从 Web3D / 前端架构切到 AI Agent 全栈？）
- **不要说**：“Web3D 没前景了我想转行 AI”。
- **要这么说**：“我不是从零转行，而是**沿着复杂交互系统的工程脉络往 AI 延伸**。我过去在 BIM/CAD 和自动驾驶仿真里长期处理重型状态机、WASM 内存治理、多人协同信道和前后端架构，这些能力放到 AI Agent 落地里恰好是稀缺项——现在市面上很多 Agent 项目止步于调 Prompt 和脚本 Demo，而真正进企业难的是**流式 Generative UI 的状态保持、长连接与断点审批的事务一致性、多模态异步管道与可观测性**。我能一个人把前端复杂交互、后端 Python/FastAPI 状态机、数据库和评测部署完整打通。”

---

## 2. 核心架构与关键文件速查

| 模块 | 关键文件 | 核心职责 |
| :--- | :--- | :--- |
| 前端工作台 | `apps/web/src/components/workspace/workspace-shell.tsx` | User/Dev 模式切换、会话/知识库/记忆/工单 4 Tab 状态与账号隔离重置 |
| 流式 Generative UI | `apps/api/app/services/ui_compiler.py`、`apps/web/src/components/workspace/generative-ui-renderer.tsx` | 4 类白名单原语、半截 JSON LIFO 自动闭合（`repair_partial_json`）、增量 `event: ui_patch`、前端状态保持与安全降级 |
| ReAct 与 HITL 编排 | `apps/api/app/services/agent.py`、`apps/api/app/routers/agent.py`、`apps/api/app/routers/chat.py` | 读写工具分级（`READ_ONLY_TOOL_NAMES` vs `HITL_WRITE_TOOL_NAMES`）、`agent_runs` 断点表、`SELECT ... FOR UPDATE` 行锁恢复 |
| 企业 IT/HR 工单系统 | `apps/api/app/models/ticket.py`、`apps/api/app/routers/tickets.py`、`apps/web/src/components/workspace/ticket-panel.tsx` | `service_tickets` 业务表（Alembic `0004`）、`TK-YYYYMMDD-XXXX` 编号、状态流转（待受理→处理中→已解决/取消）、一键灌入 IT/HR 制度 |
| Hybrid RAG & 多模态 | `apps/api/app/services/rag.py`、`apps/api/app/document_worker.py`、`apps/parser/server.py` | `pgvector` HNSW + 词法 BM25（`score_lexical_bm25`）+ RRF（`fuse_rrf`）+ 可插拔 `rerank_chunks`；异步状态机与独立 PaddleOCR 子进程隔离 |
| Token 预算裁剪 | `apps/api/app/services/context_budget.py` | `assemble_budgeted_context` 5 级优先级动态裁剪（System → 最新 User → Memory 12% → RAG 38% → History FIFO）与预算报告 |
| 标准 MCP Server | `apps/api/app/services/mcp_protocol.py`、`apps/api/app/routers/mcp.py`、`apps/api/app/mcp_server.py` | MCP `2025-03-26` JSON-RPC 2.0，同时支持 Streamable HTTP（`POST /mcp`）与本地 Stdio，按 `user_id` 隔离 |
| 三件套 Eval 评测 | `apps/api/evals/run_memory_eval.py`、`run_rag_eval.py`、`run_agent_eval.py` | 长期记忆整合（16/16）、Hybrid RAG 检索回归（16 题）、Agent 路由/载荷清洗/UI 流式编译与 XSS 拦截（12/12） |
| 鉴权、限流与防刷 | `apps/api/app/routers/auth.py`、`apps/api/app/core/rate_limit.py` | JWT + `HttpOnly` Cookie、Argon2、Redis Lua 原子限流（fail-open）、邀请码注册、四重 LLM 防刷配额 |
| 生产编排与云部署 | `docker-compose.prod.yml`、`infra/nginx/nginx.conf`、`docs/deploy-cloud.md` | 本地 7 容器生产栈 + Nginx SSE 关缓冲；公有云 Vercel + Render + Neon + Upstash 零运维部署 |

---

## 3. 高频面试深挖 Q&A（10 题）

### Q1：ReAct 编排和 HITL 审批怎么结合？为什么不直接用 LangGraph？
- **读写分离的权限边界**（`apps/api/app/services/agent.py`）：
  - **只读工具**（`search_knowledge_base`、`list_my_tickets`、`list_my_memories`）：模型在 ReAct 循环中自主调用并把结果喂回上下文，无副作用。
  - **写操作工具**（`save_user_memory`、`save_knowledge_note`、`create_service_ticket`）：绝不静默执行，一律转为 `ToolProposal`，持久化写入 `agent_runs` 断点表，向前端推 `event: interrupt` 并**释放 HTTP/SSE 连接**。
- **并发防重入与状态一致**（`apps/api/app/routers/agent.py`）：
  - `POST /agent/runs/{id}/resume` 在数据库事务中对目标 `agent_runs` 记录加行锁（`SELECT ... FOR UPDATE`）；已进入终态（`approved` / `rejected`）的审批直接返回 `409 Conflict`，杜绝双击或并发请求重复建工单。
  - 批准后在同一事务里写入 `service_tickets` 并更新原 `interrupt` 消息的 `metadata_json` 终态，刷新页面卡片状态一致。
- **为什么不用 LangGraph 而自研轻量状态机**：
  - 企业内部工作台核心诉求是**事务边界可控、SQL 与链路完全可观测、无框架版本黑盒升级成本**；业务工具数在 10 个以内时，显式状态机 + PostgreSQL 持久化断点比引入重型图框架更易调试、更易做行锁并发控制和端到端单测。如果未来演进到多 Agent 协作/长时 DAG 编排，再考虑引入 LangGraph 或 Temporal。

### Q2：流式 Generative UI 编译器是怎么设计的？为什么不直接让大模型生成 HTML/JSX？
- **安全与一致性原则**（`apps/api/app/services/ui_compiler.py`）：
  - 严禁模型输出原始 HTML 或 `eval` 动态代码，彻底消除 XSS 风险和样式失控。
  - 只暴露 **4 类受控白名单原语**（`ALLOWED_WIDGET_TYPES`）：`comparison_table`（可筛选对比表）、`checklist`（可勾选办理清单）、`calculator`（本地滑块试算器 + 一键带参数触发特批工单）、`action_card`（快捷引导卡片），并对所有文本字段清洗危险标签与长度截断（`_clean_text`）。
- **流式半截 JSON 自动闭合**（`repair_partial_json`）：
  - 模型在 ` ```ui-widget ` 代码块内逐 token 输出 JSON 时，后端流式编译器按增量游标扫描，用 **LIFO 栈**自动补全未闭合的字符串引号、数组 `]` 和对象 `}`，尝试解析并经 `validate_ui_widget` 白名单校验。
  - 只有当校验后的组件树发生实质变化时才发送 `event: ui_patch`（`status: "streaming" | "complete"`），减少前端无效重渲染。
- **前端状态保持与安全降级**（`generative-ui-renderer.tsx`）：
  - 同一 `widget_id` 稳定挂载，用户在流式渲染或后续对话中操作滑块/勾选框/筛选框时本地状态不丢失。
  - 遇到非白名单类型或无法闭合的畸形 JSON 时，安全拦截并降级为普通 Markdown 文本，不白屏不报错。

### Q3：Hybrid RAG 怎么实现？为什么用 RRF？多模态 OCR 推理卡死怎么兜底？
- **双路召回 + RRF 融合**（`apps/api/app/services/rag.py`）：
  - **向量路**：`pgvector` 768 维 HNSW 索引（强制按 `user_id` 过滤），擅长语义近义表达。
  - **词法路**：针对中英文混合与报错码/编号做了专门分词（`_CODE_TOKEN_RE` 保留连字符/下划线错误码、CJK 字符切分），用 BM25（`score_lexical_bm25`）精准命中工单号、VPN 错误码、政策条款编号。
  - **RRF（Reciprocal Rank Fusion，`fuse_rrf`）**：公式 $\text{score}(d) = \sum \frac{1}{k + \text{rank}_i(d)}$（默认 `k=60`）。优势是**只依赖排名不依赖原始分数**，天然规避了余弦相似度与 BM25 分数量纲不同、权重难调的问题；同时预留了可插拔的 `rerank_chunks` 接口。
- **独立 OCR 服务 + 硬超时隔离**（`apps/parser/server.py` + `document_worker.py`）：
  - PaddleOCR CPU 推理耗时 18–51 秒，拆成独立容器并通过 `document_worker` 异步消费（`pending → processing → ready/failed`，支持失败重试、重启过期租约恢复、删除防复活）。
  - Python 协程超时无法中止底层 C++ 推理，因此把 OCR 放进**受监督子进程**，超时直接 kill 子进程并在下次请求自动拉起，避免单个坏 PDF 堵死整个服务。

### Q4：Context Budget（Token 预算动态裁剪）与 Prefix Cache（前缀缓存）怎么兼顾？
- **问题背景**：长对话叠加多条长期记忆 + 多段 RAG 切片很容易超上下文窗口；但如果简单把动态记忆/RAG 塞在最前面、或者每轮头删最老历史（滑动窗口），会从第一个错位点开始**直接打穿大模型 Provider 的 Prefix Cache（KV Cache）**，导致 TTFT 飙升和全价 prefill 成本暴涨。
- **Prefix-Cache 友好型动静分离布局**（`apps/api/app/services/context_budget.py` 的 `assemble_budgeted_context`）：
  1. **静态前缀区（字节级稳定，吃满 KV Cache）**：`[0]` 固定 Base System Prompt + 固定 Tool Schema → `[1]`（可选）固定会话压缩摘要 → `[2..k]` 纯追加（append-only）的历史对话轮次。
  2. **动态尾部区（贴在历史之后、最新 User 之前）**：本轮按配额筛选出的长期记忆（上限 `12%`）+ Hybrid RAG 切片（上限 `38%`）→ 最后 `[k+2]` 原样保留最新一条 User 消息。
  - 这样每轮动态检索结果变化时，前面整个静态前缀 + 历史对话 **100% 逐位一致命中 Prefix Cache**，并在 `ContextBudgetReport` 中输出 `static_prefix_tokens`、`prefix_cache_eligible_pct`、`needs_compaction` 供观测。
- **水位线触发 + 蹭热缓存尾部压缩**（`build_cache_warm_compaction_messages` + `schedule_context_compaction`）：
  - 当历史轮次 ≥ 4 且上下文利用率触达 **80% 水位线**（或发生历史裁剪）时，流式回复落盘后在后台异步触发一次压缩——**绝不另起新请求重算全量历史，而是顺着刚结束这轮的热前缀末尾追加 1 条压缩指令**，让总结请求本身 100% 蹭到前文的 KV Cache 命中低价。
  - 产出的摘要以 `role="system", metadata_json={"type": "context_compaction"}` 锚点持久化进 `messages` 表（全量原始对话 100% 保留在 DB，前端列表自动过滤内部锚点）；后续轮次由 `extract_active_compaction_window` 自动载入最新摘要 + 摘要之后的新对话，形成 **“L1 最近原文 + L2 蹭缓存滚动摘要 + L3 跨会话长期记忆/RAG/只读工具按需查库”** 的三层防遗忘架构。

### Q5：标准 MCP Server 怎么落地？和普通 REST API 有什么区别？
- **协议与双传输**（`apps/api/app/services/mcp_protocol.py`、`routers/mcp.py`、`mcp_server.py`）：
  - 实现标准 MCP **`2025-03-26`** JSON-RPC 2.0 协议，支持 `initialize`、`tools/list`、`tools/call`、`resources/list`、`resources/read`。
  - 一套 `handle_mcp_jsonrpc` 逻辑同时挂在 **Streamable HTTP（`POST /mcp`）** 和 **本地 Stdio（`python -m app.mcp_server`）** 两种传输层上。
- **权限与安全复用**：HTTP 端复用 JWT / Cookie 用户身份，所有工具与资源（知识库检索、工单列表、长期记忆、提单提案）严格按 `user_id` 隔离；涉及建工单时同样只创建 HITL 审批断点（`_propose_ticket_checkpoint`），不绕过人工确认。
- **与 REST API 的区别**：MCP 提供自描述的工具 Schema 与统一握手协议，Claude Desktop、Cursor 等任意 MCP Host 无需手写对接代码即可发现并编排 AI Workspace 的能力。

### Q6：三件套 Eval 怎么设计？如何回应面试官对“100% / 16 题”的追问？
- **三套确定性回归评测**（`apps/api/evals/`）：
  1. **Memory Eval**（`run_memory_eval.py`）：16 条黄金用例，验证对话后记忆提取与 `ADD / UPDATE / DELETE / NOOP` 整合裁决不退化（`16/16`）。
  2. **RAG Eval**（`run_rag_eval.py`）：16 条覆盖精确错误码、政策条款、多跳语义的黄金查询集，自动化计算 `Recall@1 / Recall@3 / MRR@3 / NDCG@3` 并对比 `vector / lexical / hybrid` 三路。
  3. **Agent & UI Eval**（`run_agent_eval.py`）：12 条用例覆盖 3 类能力——工具路由与槽位抽取（6 题，含普通问答负例）、载荷合并与引用 `[n]` 清洗（2 题）、流式 Generative UI 增量编译 + 非白名单拦截 + XSS 消毒（4 题），当前 `12/12`。
- **高情商防追问口径（一定要主动说清楚）**：
  - 坦诚说明：当前 16 题 RAG / 12 题 Agent 是**离线确定性回归基准集**（RAG 基线在无外部 Embedding 依赖的 `local-hash` 模式下跑通 CI 防退化），不是大规模线上 Benchmark。
  - 给出生产演进路径：上线真实流量后，会沉淀真实用户 Bad Case 扩充到 200+ 题黄金集，结合线上 768 维语义 Embedding 对比单路 vs Hybrid 提升幅度，并引入 LLM-as-a-Judge 评估答案忠实度（Faithfulness）和引用幻觉率。

### Q7：SSE 流式对话怎么避免拖垮数据库连接池？Nginx 反代 SSE 有什么坑？
- **两段式短事务落盘**（`apps/api/app/routers/chat.py`）：
  1. 流开始前：短事务写入用户消息并立即归还 DB 连接；
  2. 流式推字期间：纯异步调用 LLM 并推 SSE，**完全不持有数据库连接**；
  3. 流结束或客户端中断后：新开短事务写入助手回复、引用元数据、`ui_widgets` 和 `token_usage_logs`；落盘失败显式推 `error` 事件，不伪装 `done`。
- **Nginx SSE 关缓冲**（`infra/nginx/nginx.conf`）：响应头 `X-Accel-Buffering: no`，Nginx 配 `proxy_http_version 1.1`、`Connection ""`、`proxy_buffering off`、`proxy_cache off`、`gzip off`、`proxy_read_timeout 300s`。

### Q8：鉴权、限流与公网演示防刷怎么设计？Redis 挂了怎么办？
- **鉴权**：`Authorization: Bearer` 优先 + `HttpOnly` Cookie，Argon2 密码哈希，生产强制校验 `JWT_SECRET` ≥ 32 字符；支持可选 `REGISTER_INVITE_CODE` 邀请码注册 + IP 限流防批量注册，生产环境自动隐藏 Developer Mode。
- **Redis Lua 原子限流 + fail-open**（`apps/api/app/core/rate_limit.py`）：Lua 脚本保证计数与过期原子性，返回标准 `X-RateLimit-*` 与 `429 Retry-After`；Redis 异常时 **fail-open** 放行并记录降级，不因缓存故障拖垮主站。
- **四重 LLM 防刷**（`enforce_llm_quota`）：
  1. 单用户每分钟对话频控（`RATE_LIMIT_LLM_REQUESTS`）
  2. 单用户每日对话配额（`LLM_DAILY_USER_LIMIT`）
  3. 全站每日总调用熔断（`LLM_DAILY_GLOBAL_LIMIT`）
  4. 单次输入字数上限（`LLM_MAX_INPUT_CHARS`）+ 最大输出 Token 上限（`LLM_MAX_OUTPUT_TOKENS`）

### Q9：多用户隔离和 Token 账单审计怎么保障？
- 所有会话、消息、文档、记忆、审批、工单及 MCP 调用均强制按 `user_id` 过滤，跨用户访问返回 `404`（不暴露资源存在性）；前端切换账号按用户 ID 重挂载组件防止草稿残留。
- `token_usage_logs` 的 `conversation_id` / `message_id` 外键设为 `ondelete="SET NULL"`，用户删会话后账单审计记录依然保留。

### Q10：实际踩过哪些生产/工程坑？（挑 2–3 个讲）
1. **非 root 容器 PaddleX 缓存权限坑**：`apps/parser/Dockerfile` 切 `USER parser` 后未显式设 `HOME` 与 `PADDLE_PDX_CACHE_HOME`，模型误写不可写的 `/root/.paddlex` 且绕过挂载卷；显式配置后 1.1G 模型稳定落盘卷内。
2. **LLM 生成工单带模板占位符与引用角标**：早期 `create_service_ticket` 没约束描述格式，模型把 `【请填写姓名】` 和 `[2]` 引用角标直接塞进工单正文；通过收紧 Tool Schema 约束 + 服务端正则清洗 + 补进 `agent_trajectory_golden.json` 回归用例彻底根治。
3. **开发/生产 Docker Compose 互踩与 XFF 伪造**：为开发栈独立命名 `ai-fullstack-dev` 去掉固定 `container_name`；在 Nginx 层覆写 `X-Forwarded-For` 防止客户端伪造头绕过登录限流。

---

## 4. 可直接引用的真实量化数据（带口径说明）

| 指标 | 实测结果 | 实测口径 / 对应来源 |
| :--- | :--- | :--- |
| 生产栈冷启动 E2E | **7/7 全通过** | `scripts/e2e_smoke.py`，经 Nginx `:8080`（鉴权/RAG/SSE/HITL/隔离/账单） |
| `/api/health/ready` 压测 | **501.6 req/s**，P50 `11.8ms`，P95 `41.6ms` | `scripts/load_test.py`，本地 7 容器栈 50 请求 / 10 并发，100% 200 OK |
| 并发 SSE 压测 | **4/4 无断流**，首字/流控稳定 | `scripts/load_test.py` + 本地压测记录 |
| 容器内真实 OCR 全链路 | 2 页扫描 PDF `51.29s` / 1 页表格 PDF `30.19s` / PNG `18.09s` | `scripts/document_smoke.py`，CPU 推理，表格整体切片 + 页码命中 |
| Memory Eval | **16/16（100%）** | `apps/api/evals/run_memory_eval.py` 黄金集回归 |
| Hybrid RAG Eval | **Recall@1 93.75% / Recall@3 100% / MRR@3 0.969 / NDCG@3 0.977** | `apps/api/evals/rag_baseline.json`（16 题确定性离线回归集，`local-hash`，`rrf_k=60`） |
| Agent & UI Eval | **12/12（100%）** | `apps/api/evals/agent_baseline.json`（路由 6/6 + 载荷清洗 2/2 + UI 编译/XSS 4/4） |

---

## 5. 5 分钟现场演示 Checklist（推荐公网直接演）

### 演示前 1 分钟准备
- [ ] **公网模式（首选，零启动成本）**：提前打开线上 Vercel 地址并访问一次 `https://ai-fullstack-56co.onrender.com/health/ready` 唤醒 Render 免费实例（避免现场等 30–50 秒冷启动），提前登录演示账号。
- [ ] **本地模式（如需展示 Developer Mode 与 OCR）**：启动 `docker compose -f docker-compose.prod.yml up -d`，确认 `http://localhost:8080` 与 7 容器全健康，预先解析好 1 份带表格的 PDF。

### 5 分钟演示动线（按“真实企业业务 → Agent 交互亮点 → 工程底座”推进）
1. **一键初始化企业知识库（0.5 min）**：切到「知识库」Tab，点击「一键加载企业 IT/HR 示例制度」，展示两份制度文档自动切片入库并可检索。
2. **Hybrid RAG + 流式 Generative UI（1.5 min）**：回到对话，提问差旅报销或 VPN 故障对比场景（如「对比一下一线和新一线城市的差旅住宿和餐补标准，帮我算一下出差 5 天的报销上限」），展示：
   - 回答附带制度条款出处；
   - **流式渲染出交互式滑块计算器 / 对比表**，现场拖动天数滑块实时试算，且无任何原始 HTML 注入风险。
3. **ReAct + HITL 断点审批建工单（1.5 min）**：点击计算器里的快捷按钮或直接说「帮我提一个 IT 工单：出差需要开通公司 VPN 权限，急用」，展示：
   - 对话中弹出 **HITL 审批卡片**（此时后台已落 `agent_runs` 断点并释放连接）；
   - 点击「批准执行」→ 自动生成 `TK-YYYYMMDD-XXXX` 工单；
   - 切到「工单」Tab 演示状态流转（待受理 → 处理中 → 已解决）。
4. **跨会话长期记忆（0.5 min）**：说「记住：我经常去上海出差，默认按一线城市标准算」，批准后新建会话验证记忆自动注入。
5. **技术底座收尾（1 min）**：（本地可切开 Developer Mode 抽屉，公网可切回代码/架构图）点出 SSE 两段式短事务、MCP Server 双传输、Context Budget 裁剪与三件套 Eval，顺势把话语权引向自己最熟的深挖题。
