# ai-fullstack

面向生产级 AI 应用（`Next.js + TS` / `FastAPI + Python` / `PostgreSQL + pgvector` / `Redis`）的最小 Monorepo 骨架。

## 目录结构

- `apps/web`：Next.js (App Router + TypeScript) 前端
- `apps/api`：FastAPI 后端（兼容 `uv` 与标准 `python3 -m venv`）
- `packages/shared`：前后端契约与共享说明
- `docker-compose.yml`：本地 PostgreSQL (`pgvector`) + Redis 基础设施

## 快速启动（Day 1 联调）

### 1. 准备环境变量

```bash
cp .env.example .env
```

### 2. 启动 PostgreSQL (pgvector) + Redis

```bash
docker compose up -d
docker compose ps
```

### 3. 启动 FastAPI 后端 (`http://localhost:8000`)

推荐使用 `uv`（若未安装可执行 `brew install uv`），或直接使用本机 `python3`：

```bash
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

健康检查：`curl http://localhost:8000/health`

### 4. 启动 Next.js 前端 (`http://localhost:3000`)

```bash
cd apps/web
npm install
npm run dev
```

打开 `http://localhost:3000`，页面会自动请求 `http://localhost:8000/health/ready` 并展示联调状态。

## Day 2：AI 工作台底座与真实用户注册

后端依赖安装后，在 `apps/api` 执行 `.venv/bin/alembic upgrade head` 创建业务表，再启动前后端。前端首页已构建为真正的 AI 对话与知识库工作台，全面使用 Vercel UI SDK（`@ui-sdk/react` / `@ui-sdk/core`）的 `Dialog`、`Drawer`、`Tabs`、`Switch`、`Field`、`Textarea`、`Avatar` 与 `ScrollArea` 组件；修改组件前请参考已安装的 `node_modules/@ui-sdk/react/docs/` 文档。

在侧边栏或顶栏点击「注册账号」打开弹窗，填写昵称、邮箱与测试密码并提交，浏览器真实调用 `POST /users` 将记录写入 PostgreSQL。注册完成后，对话流会自动记录一条带「查看请求链路」入口的系统动态；点击即可唤出默认隐藏的右侧调试抽屉（或在左下角点击「链路调试」），查看 `GET /health/ready` 探活状态、`request_id`、SQL 模板与事务提交时间线（密码始终脱敏为 `[已隐藏]`）。重复邮箱返回 `409`；仅 `APP_ENV=development` 返回 `trace` 轨迹，非开发环境省略。

数据库可独立核验（在仓库根目录，替换为响应中的实际 ID）：

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
SELECT id, email, display_name, is_active, created_at
FROM users WHERE id = '响应中的用户 UUID';
```

验证命令：后端 `cd apps/api && .venv/bin/pytest`；前端 `npm --workspace apps/web test`、`npm --workspace apps/web run typecheck`、`npm run web:build`。当前没有独立 lint 脚本。

## Day 3：JWT 鉴权、Redis 限流与 Token 用量统计

- 鉴权采用 **`Authorization: Bearer` 优先 + `HttpOnly` Cookie（`SameSite=Lax`）** 方案，提供 `POST /auth/login`、`GET /auth/me`、`POST /auth/logout`；非 `development` 环境启动时强制校验 `JWT_SECRET` 强度（`lifespan` 启动阶段）。
- 基于 Redis Lua 原子计数提供固定窗口限流，正常返回 `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset`，超限返回 `429` 与 `Retry-After`（Redis 异常时 fail-open 降级放行并记录 `trace`）。
- 提供 `GET /usage/summary` 与 `POST /usage/records` 按当前登录用户聚合与写入 `token_usage_logs`；前端工作台启动时通过 `GET /auth/me` 自动恢复登录态并展示个人 Token 用量与退出登录入口。

## Day 4：OpenAI 兼容 LLM、SSE 流式对话与会话持久化

- 后端新增 `apps/api/app/services/llm.py` 与 `apps/api/app/routers/chat.py`，提供 `GET/POST/DELETE /conversations`、`GET /conversations/{id}/messages` 与 `POST /conversations/{id}/messages/stream`（`text/event-stream` + `X-Accel-Buffering: no`）。
- 全部会话与流式接口均受 `require_authenticated_user` 保护（JWT + Redis 限流）并按 `user_id` 严格隔离；流式接口采用“流前短事务写用户消息并释放连接 → 流中纯异步推字 → 流结束/中断后独立短事务写助手回复与真实 `TokenUsageLog`”的两段式落盘策略。
- 在 `.env` 配置 `LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL` 后可直连任意 OpenAI 兼容模型；`LLM_API_KEY` 留空时自动回退到带 `provider: "mock"` 明确标记的本地模拟流，便于零成本联调打字机效果、停止生成与 Token 记账。
- 前端工作台通过 `fetch` + `ReadableStream` + `AbortController` 接入真实流式对话、侧边栏历史会话管理（新建/切换/删除）与用量自动刷新。

## Day 5：文档分块、向量入库与 `pgvector` 最小 RAG 检索

- 后端新增 `apps/api/app/services/rag.py` 与 `apps/api/app/routers/documents.py`，提供 `GET/POST/DELETE /documents` 与 `POST /documents/search`，支持段落感知重叠分块（500 字符 / 80 字符重叠）、本地 Ollama（`embeddinggemma-2` 768 维免 Key）或 OpenAI 兼容 `/embeddings`，以及无配置时的 768 维确定性本地哈希向量回退，真实写入 PostgreSQL `pgvector`（HNSW 余弦索引）。
- 对话接口 `POST /conversations/{id}/messages/stream` 在 `rag_enabled: true` 时自动执行用户隔离的 Top-K 向量检索，将命中片段注入系统上下文，并通过 SSE `meta.citations` 与数据库 `metadata_json.citations` 返回引用来源。
- 前端「知识库」面板支持 `.md`/`.txt` 文件上传与粘贴文本入库、文档列表管理与 `pgvector` 实时召回测试；对话页助手气泡下方直接展示本次命中的文档参考来源与相似度分数。

## PDF 与图片知识库导入

知识库支持 PDF、PNG/JPEG（最大20 MiB、PDF最多30页），保留 Markdown/TXT 与粘贴正文入口。文件由独立本地 PaddleOCR 服务解析，数据库 worker 持久化处理状态；就绪后可检索，回答引用显示页码并可查看原文件。处理失败可重试。详细接口见 [共享契约](packages/shared/README.md)，实测及边界见 [本轮验收记录](docs/handoffs/2026-12-14-document-parsing.md)。

本地启动（先按上文安装 API/前端依赖和启动数据库；API 新增 `python-multipart`）：

本机已有独立`ollama`容器时，可执行`docker start ollama`恢复向量服务，再用`docker exec ollama ollama list`核对`embeddinggemma-2`。本项目基础Compose只管理PostgreSQL/Redis，不会自动启动这个独立容器。

```bash
uv pip install --python apps/api/.venv/bin/python -e 'apps/api[dev]'
uv venv --python 3.12 apps/parser/.venv
uv pip install --python apps/parser/.venv/bin/python -r apps/parser/requirements.txt
# 终端 1：只监听本机；首次解析会下载模型并初始化
cd apps/parser
.venv/bin/uvicorn server:app --host 127.0.0.1 --port 8010 --workers 1 --limit-concurrency 4
# 终端 2：在 apps/api 启动 API（同上文）
# 终端 3：与 API 使用同一份 .env、向量模型和原文件目录
cd apps/api
.venv/bin/python -m app.document_worker
```

以上目录切换按各独立终端相对仓库根目录执行。现有 `.venv` 可直接复用，不需重建。默认 PP-StructureV3 + CPU；切换解析方案可在启动 parser 前设置 `DOCUMENT_PARSER_BACKEND=vl`。实际测试版本为 PaddleOCR/PaddleX 3.8.0、PaddlePaddle 3.3.1；关闭 oneDNN 加速以规避本机观察到的不支持算子错误。CPU 解析可能需要几十秒，长文档可拆分处理。

也可用 `docker compose -f docker-compose.yml -f docker-compose.ocr.yml up -d --build` 在 Docker 启动解析服务；开发环境 API 与 worker 仍在宿主机运行。生产 Compose 已包含 parser、worker 和私有共享文件卷；数据库迁移先由 API 启动入口完成。**API 与 worker 必须使用同一 embedding 服务和配置**；容器内的宿主服务地址应使用 `host.docker.internal`，不能填容器自己的 `localhost`。

原文件和解析 JSON 默认保存在 `.data/documents`（已忽略 Git），可用 `DOCUMENT_STORAGE_DIR` 改成绝对私有目录；备份/恢复时数据库和该目录应成对保留。模型缓存独立于资料。解析服务不接受外部 URL，也不在生产编排中公开端口。相关配置见 `.env.example`。服务端推理默认240秒硬超时，API等待默认300秒；前者应短于后者。

可复现的合成中文样本与比较：

```bash
apps/parser/.venv/bin/python apps/parser/benchmark.py structure
apps/parser/.venv/bin/python apps/parser/benchmark.py vl
apps/parser/.venv/bin/pytest apps/parser/test_server.py -q
# API、parser、worker 均启动后：真实 HTTP 上传、检索、原文件逐字节回读
apps/api/.venv/bin/python scripts/document_smoke.py
# 可选：额外调用已配置的聊天模型进行一次真实问答
apps/api/.venv/bin/python scripts/document_smoke.py --ask-model
```

结果位于 `.data/parser-evaluation`。样本为合成扫描 PDF、表格 PDF 和截图，不能视为真实合同、低清照片或所有版式的准确率评估；脚本只清理自己创建的测试账号和文件。浏览器测试辅助脚本 `scripts/serve_document_fixture.py` 仅在回环地址提供该合成 PDF，测试后应关闭。

## Day 5.5：Persistent Agent（跨会话长期记忆 + HITL 断点审批恢复）

- 新增 `user_memories`（768 维 `pgvector` 跨会话长期记忆）与 `agent_runs`（持久化 Checkpoint 审批表）及迁移 `0003_persistent_agent`。
- 提供 `GET/POST/DELETE /memories`、`GET /agent/runs` 与 `POST /agent/runs/{id}/resume`；发消息时自动跨会话召回用户长期记忆，遇到敏感写入意图（如「记住：…」「保存到知识库：…」）自动触发 `event: interrupt` 挂起并释放连接，前端对话气泡内联渲染「批准执行 / 拒绝」审批卡片，批准后从断点恢复落库。

## Day 6：生产容器化、Nginx 反代（SSE 关缓冲）与并发压测

- 后端生产镜像 `apps/api/Dockerfile`：两阶段 `python:3.12-slim` 构建，仅安装生产依赖（无 `-e`、无 `[dev]`），非 root 用户运行，不拷贝 `.env`；启动入口 `apps/api/entrypoint.sh` 自动执行 `alembic upgrade head` 后以 `exec uvicorn app.main:app --host 0.0.0.0 --port 8000` 启动（无 `--reload`）。
- 前端生产镜像 `apps/web/Dockerfile`：开启 `output: "standalone"`，三阶段 `node:20-alpine` 构建，编译期注入 `NEXT_PUBLIC_API_BASE_URL=/api`（走同源反代），运行期以非 root 用户启动 `node apps/web/server.js`。
- Nginx 反代 `infra/nginx/nginx.conf`：统一监听 `:80`，`/` 转发至 `web:3000`，`/api/` 剥离前缀转发至 `api:8000`，并针对 SSE 显式配置 `proxy_http_version 1.1`、`Connection ""`、`proxy_buffering off`、`proxy_cache off`、`gzip off` 与 `proxy_read_timeout 300s`。
- 生产编排 `docker-compose.prod.yml`：一键编排 `postgres`、`redis`、`api`、`web`、`nginx`（默认映射宿主机 `${NGINX_PORT:-8080}:80`），强制要求通过环境变量传入 >= 32 字符的 `JWT_SECRET`：

```bash
JWT_SECRET="$(openssl rand -hex 32)" docker compose -f docker-compose.prod.yml up -d --build
```

- 异步并发与 SSE 压测脚本 `scripts/load_test.py`：并发压测 `/health/ready`（QPS + P50/P95/P99）、并发 SSE 流式对话（TTFT 与总耗时）并验证 Redis 限流 `429`：

```bash
apps/api/.venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8000
```

## Day 7：冷启动端到端验收

- 新增冷启动全链路验收脚本 `scripts/e2e_smoke.py`，针对从空库启动的生产容器栈（经由 Nginx `:8080`）自动验证 7 项核心能力：
  1. 前端 `GET /` 与后端 `GET /api/health/ready`（校验 `env=production`、Postgres 与 Redis 就绪）
  2. 注册 → 登录（`HttpOnly` Cookie + Bearer JWT）→ `/auth/me`
  3. 知识库文档入库与 `pgvector` 向量召回
  4. 会话创建、SSE RAG 流式对话（`meta.citations` + `delta` + `done`）与数据库持久化
  5. Persistent Agent：敏感写入 `event: interrupt` 挂起 → `POST /api/agent/runs/{id}/resume` 批准 → 跨会话长期记忆召回
  6. 跨用户数据隔离（用户 B 访问/删除用户 A 资源返回 `404`）
  7. 删除会话后 Token 用量账单完整保留（`ON DELETE SET NULL`）

```bash
apps/api/.venv/bin/python scripts/e2e_smoke.py --base-url http://127.0.0.1:8080 --expect-env production
```

## 7 天演进路线

- Day 1：Monorepo 骨架 + Docker (`pgvector` / `redis`) + 前后端 `/health` 联调
- Day 2：SQLAlchemy 2.0 (async) + Alembic 迁移 + 核心表建模
- Day 3：JWT 鉴权 + Redis 限流 + Token 用量落库
- Day 4：OpenAI 兼容接口 + SSE 流式输出 + 会话管理
- Day 5：文档上传解析 + 分块 + `pgvector` 最小 RAG 检索
- Day 6：多阶段 Dockerfile + Nginx（SSE 关缓冲）+ 错误监控与并发压测
- Day 7：冷启动端到端验收 + 英文演示复盘
