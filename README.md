# AI Workspace · ai-fullstack

面向生产级 AI 应用的全栈 Monorepo 工程：`Next.js + TypeScript` 前端、`FastAPI + Python` 后端、`PostgreSQL/pgvector`、`Redis` 与独立 OCR 文档解析服务。

## 项目定位

**AI Workspace** 是一个默认干净、面向日常使用的个人知识与对话工作台（User Mode）：支持流式对话、知识库文档检索、个人长期记忆管理与人机协同审批，界面不暴露工程术语。

侧边栏底部可一键开启 **Developer Mode**，在同一工作台内展示全栈链路追踪、SQL 执行时间线、Token 用量统计与 `pgvector` 召回调试工具，兼顾产品体验与全栈可观测性展示。

## 核心能力矩阵

| 能力 | 实现说明 |
| --- | --- |
| SSE 流式对话与两段式落盘 | `text/event-stream` 流式输出，支持停止生成；流前短事务写入用户消息并释放连接，流中异步推字，流结束/中断后独立短事务写入助手回复与真实 `token_usage_logs` 记录 |
| 多模态 Hybrid RAG | 支持 PDF / PNG / JPEG / MD / TXT（PDF ≤ 30 页，单文件 ≤ 20 MiB）；独立 PaddleOCR 解析服务 + 持久化异步 Document Worker；**PG 原生混合检索（`pgvector` HNSW 语义 + BM25 词法 RRF 融合 + 可插拔 Rerank）** 与 RAG Eval 基准（`apps/api/evals/run_rag_eval.py`）；回答展示页码引用并可跳转原文件 |
| ReAct 多步 Agent Runtime & HITL | 读写权限分级：**只读工具**（`search_knowledge_base` / `list_my_tickets` / `list_my_memories`）在受限 `max_steps` 护栏内自动闭环并推送 `event: tool_step` 轨迹；**敏感写操作**（长期记忆 / 知识库 / 服务工单）触发 `event: interrupt` 挂起并释放连接，`POST /agent/runs/{id}/resume` 带 `SELECT ... FOR UPDATE` 行锁防并发重入 |
| Context Engineering & 长期记忆 | 基于 Token 预算的优先级上下文裁剪器（`services/context_budget.py`），按 System → 记忆 → RAG → 历史动态控量；`pgvector` 768 维跨会话记忆 + 后台整合（ADD/UPDATE/DELETE/NOOP 裁决）与黄金集 Eval（`apps/api/evals/`） |
| 标准 MCP Server | 实现 JSON-RPC 2.0 MCP 协议（`2025-03-26`），支持 **Streamable HTTP (`POST /mcp`)** 与 **Stdio CLI (`python -m app.mcp_server`)**，将知识库检索、工单查询、长期记忆及 HITL 提单暴露给 Claude Code / Cursor 等外部客户端 |
| 流式 Generative UI（Intelligent UI） | 借鉴 OpenAI Intelligent UI 架构：服务端增量流式编译器（`services/ui_compiler.py`）支持半截 JSON 自动闭合与增量 `event: ui_patch` 推送；端侧基于白名单设计系统原语（试算器 / 对比表 / 清单 / 动作卡）实现**零 XSS 渲染与流式局部状态保持**，并与 HITL 工单审批联动 |
| 鉴权与原子限流 | JWT（`Authorization: Bearer` 优先）+ `HttpOnly` Cookie（`SameSite=Lax`）；Argon2 密码哈希；Redis Lua 原子固定窗口限流（超限 `429` + `Retry-After`，Redis 异常 fail-open 降级） |
| Developer Mode 观测抽屉 | 侧边栏开关切换；展示 `/health/ready` 探活、`request_id`、SQL 模板与事务提交时间线、Token 用量，以及 `pgvector` 召回调试工作台 |

## 系统架构图

```mermaid
flowchart LR
    Browser["Browser / AI Workspace"] --> Nginx["Nginx Reverse Proxy"]
    Nginx -->|"/"| Web["Web (Next.js standalone)"]
    Nginx -->|"/api/"| API["API (FastAPI)"]
    API --> PG["PostgreSQL (pgvector)"]
    API --> Redis["Redis"]
    API --> Worker["Document Worker"]
    API --> Storage["Shared Volume /data/documents"]
    Worker --> Storage
    Worker --> PG
    Worker --> Parser["PaddleOCR Parser"]
    API --> Parser
    API --> LLM["OpenAI-compatible LLM / Ollama"]
    Worker --> LLM
```

## 技术栈一览

| 层级 | 技术 |
| --- | --- |
| 前端 | Next.js 15 App Router、React 19、TypeScript、`@ui-sdk/react`、`react-markdown` |
| 后端 | FastAPI、Pydantic Settings、SQLAlchemy 2.0 (async)、Alembic、httpx、PyJWT、pwdlib (Argon2) |
| 数据与缓存 | PostgreSQL 16 + `pgvector`（HNSW 余弦索引，768 维）、Redis 7 + Lua 原子限流 |
| 文档解析 | PaddleOCR / PaddleX 3.8.0（PP-StructureV3，CPU）、PaddlePaddle 3.3.1、PyMuPDF、Pillow |
| LLM 与向量 | 任意 OpenAI 兼容 `/chat/completions` 与 `/embeddings`；支持本地 Ollama `embeddinggemma-2`；未配置时回退到带标记的本地模拟流与确定性哈希向量 |
| 交付与运维 | 多阶段 Dockerfile、Nginx 1.27（SSE 关缓冲）、Docker Compose（开发基础设施与生产容器栈） |
| 测试与验证 | pytest、Vitest + Testing Library、TypeScript typecheck、Next build、70 条自动化 Eval 套件、延迟与成本压测脚本 |

## 工程质量与可验证交付物（Evals · Postmortems · Benchmarks）

区别于仅包含 UI 截图的 Demo，本仓库内置三套可复现的工程验证资产：

1. **70 条自动化 Eval 套件（4 大维度一键回归）**：
   - 入口：`cd apps/api && .venv/bin/python -m evals.run_all_evals`
   - 覆盖 **RAG 混合检索**（16 条查询 / 14 篇语料，实测 Hybrid `Recall@3 = 100.0%`、`MRR@3 = 96.9%`）、**长期记忆抽取与合并**（20 条黄金用例）、**Agent 工具路由 / Generative UI 流式编译与 XSS 防护**（20 条用例，实测 `20/20`）、以及 **Harbor 风格隔离沙箱终态 / 轨迹 / RBAC-SoD 评测**（14 个场景，实测 `14/14`，支持 `--live` 实调大模型与 `--compare-baseline` 回归拦截）。
2. **脱敏失败 Trace 排查复盘**：[`docs/failure-trace-postmortems.md`](docs/failure-trace-postmortems.md)
   - 基于本仓库真实修复提交与可复现 Trace，复盘 **工单 SoD 职责分离缺陷（`8072d3d`）**、**HITL 并发双击重入与行锁幂等（`409`）**、**纯向量检索错误码漏召回与 Hybrid RRF 救回（`a3c4168`）** 三类典型 AI 工程故障。
3. **端到端延迟与成本压测报告**：[`docs/benchmarks.md`](docs/benchmarks.md)
   - 入口：`cd apps/api && .venv/bin/python -m evals.run_benchmark`（支持 `--live` 实测线上模型 TTFT）。
   - 本地实测摘要：Hybrid RAG（100 chunks）P50 `3.223 ms` / P95 `3.635 ms`；`StreamingUiCompiler` P50 `0.501 ms` / `1913.8 ops/s`；Sandbox Agent 全链路 P50 `1.187 ms` / P95 `1.947 ms`；按真实 Prompt + 工具 Schema Token 实测，单轮 ReAct+HITL 对话千次估算成本约 `¥4.49`（缓存未命中基准）。

## 目录结构

```text
ai-fullstack/
├── apps/
│   ├── api/                 # FastAPI 后端、Alembic 迁移、Document Worker、Eval
│   ├── parser/              # 本地 PaddleOCR 文档解析服务（独立镜像）
│   └── web/                 # Next.js App Router 前端（User Mode / Developer Mode）
├── packages/
│   └── shared/              # 前后端接口与 SSE 契约说明
├── infra/
│   └── nginx/nginx.conf     # 生产反代（/api/ 剥离前缀、SSE 关缓冲、21 MiB 上传上限）
├── scripts/                 # 冷启动 E2E、并发压测、文档冒烟脚本
├── docs/                    # 项目文档入口与 archive/ 历史归档
├── docker-compose.yml       # 本地 PostgreSQL + Redis
├── docker-compose.ocr.yml   # 本地解析服务编排
├── docker-compose.prod.yml  # 生产容器栈（Nginx / Web / API / Worker / Parser）
└── .env.example             # 环境变量模板
```

## 推荐演示路径（5 分钟）

1. **普通用户视角**：打开工作台 → 注册/登录 → 进入「对话」新建会话，输入问题查看流式回复与停止生成。
2. **知识库与多模态引用**：上传一份 PDF 或图片，等待异步解析完成后提问；展开回答引用查看页码，并跳转查看原文件。
3. **长期记忆与审批**：发送「记住：我偏好简洁中文回复」，在对话内联审批卡片点击「批准执行」；新建会话验证跨会话记忆召回，再到「记忆」页管理条目。
4. **Developer Mode 视角**：在侧边栏底部开启「开发者模式」→ 打开调试抽屉查看 `/health/ready`、`request_id` 与 SQL 时间线；查看 Token 用量；在「知识库」的 `pgvector` 召回调试中查看 Top-3 命中切片与相似度分数。

## 快速启动

### 本地开发

```bash
cp .env.example .env
docker compose up -d  # 启动 PostgreSQL (pgvector) 与 Redis
```

后端（`http://localhost:8000`）：

```bash
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --port 8000
```

前端（`http://localhost:3000`）：

```bash
npm install
npm --workspace apps/web run dev
```

多模态文档解析需同时启动解析服务与 worker（首次解析会下载模型）：

```bash
# 安装解析服务依赖
uv venv --python 3.12 apps/parser/.venv
uv pip install --python apps/parser/.venv/bin/python -r apps/parser/requirements.txt
# 终端 1：解析服务（仅监听本机）
cd apps/parser && .venv/bin/uvicorn server:app --host 127.0.0.1 --port 8010 --workers 1 --limit-concurrency 4
# 终端 2：与 API 共享同一份 .env 与存储目录
cd apps/api && .venv/bin/python -m app.document_worker
```

也可以在 Docker 启动解析服务：`docker compose -f docker-compose.yml -f docker-compose.ocr.yml up -d --build`，此时 API 与 worker 仍在宿主机运行。`LLM_API_KEY` 留空时使用明确标记的本地模拟流；`EMBEDDING_API_BASE` 留空时使用本地确定性哈希向量，配置 Ollama 后可使用 `embeddinggemma-2`。

### 生产容器栈（`docker-compose.prod.yml`）

```bash
JWT_SECRET="$(openssl rand -hex 32)" docker compose -f docker-compose.prod.yml up -d --build
```

- 默认入口：`http://localhost:8080`（可通过 `NGINX_PORT` 调整）。
- 编排包含 `postgres`、`redis`、`api`、`document-worker`、`parser`、`web`、`nginx`；`api` 入口自动执行 `alembic upgrade head` 后启动。
- `api` 与 `document-worker` 共享 `document_data` 卷（容器内 `/data/documents`）；`parser` 模型缓存位于 `parser_models` 卷（`/home/parser/.paddlex`），且不对外暴露端口。首次解析会自动下载 PaddleOCR 模型，冷缓存下可能需要数分钟乃至更久（默认解析超时已放宽至 1800s）。

## 自动化测试与验证

```bash
# 后端单元/集成测试
cd apps/api && .venv/bin/pytest -q

# RAG Hybrid (RRF) 对比基准评测
cd apps/api && .venv/bin/python -m evals.run_rag_eval --save-report evals/rag_baseline.json

# Agent 工具路由与流式 Generative UI 编译器评测（三件套 Eval）
cd apps/api && .venv/bin/python -m evals.run_agent_eval --save-report evals/agent_baseline.json

# 标准 MCP Server（本地 Stdio 模式，供 Claude Code / Cursor 挂载）
cd apps/api && .venv/bin/python -m app.mcp_server --user-email demo@example.com

# 文档解析服务测试
apps/parser/.venv/bin/pytest apps/parser/test_server.py -q

# 前端单元测试、类型检查与生产构建
npm --workspace apps/web test
npm --workspace apps/web run typecheck
npm --workspace apps/web run build

# 生产容器栈冷启动端到端验收（经 Nginx）
apps/api/.venv/bin/python scripts/e2e_smoke.py --base-url http://127.0.0.1:8080 --expect-env production

# 异步压测：健康检查 QPS/P95、并发 SSE TTFT、Redis 限流 429
apps/api/.venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8080/api

# 可选：真实 HTTP 文档上传、检索与原文件逐字节回读
apps/api/.venv/bin/python scripts/document_smoke.py
```

## 相关文档索引

- 面试回顾与项目复盘指南：[`docs/interview-prep.md`](docs/interview-prep.md)
- 云端低成本 24×7 部署指南：[`docs/deploy-cloud.md`](docs/deploy-cloud.md)
- 产品定位与界面约定：[`apps/web/PRODUCT.md`](apps/web/PRODUCT.md)
- 前后端接口与 SSE 契约：[`packages/shared/README.md`](packages/shared/README.md)
- 文档入口与历史归档说明：[`docs/README.md`](docs/README.md)
