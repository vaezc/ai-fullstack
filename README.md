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

打开 `http://localhost:3000`，页面会自动请求 `http://localhost:8000/health` 并展示联调状态。

## 7 天演进路线

- Day 1：Monorepo 骨架 + Docker (`pgvector` / `redis`) + 前后端 `/health` 联调
- Day 2：SQLAlchemy 2.0 (async) + Alembic 迁移 + 核心表建模
- Day 3：JWT 鉴权 + Redis 限流 + Token 用量落库
- Day 4：OpenAI 兼容接口 + SSE 流式输出 + 会话管理
- Day 5：文档上传解析 + 分块 + `pgvector` 最小 RAG 检索
- Day 6：多阶段 Dockerfile + Nginx（SSE 关缓冲）+ 错误监控与并发压测
- Day 7：冷启动端到端验收 + 英文演示复盘
