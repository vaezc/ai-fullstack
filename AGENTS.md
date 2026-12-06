# AGENTS.md

本项目是 AI 全栈工程骨架（`Next.js + TypeScript` + `FastAPI + Python` + `PostgreSQL/pgvector` + `Redis`）。所有参与本仓库的 Agent 与协作者须遵守以下规则：

## 1. 模块边界
- `apps/web`：Next.js App Router 前端，只负责 UI、交互状态与调用 `apps/api`，不直接连数据库或持有服务端密钥。
- `apps/api`：FastAPI 后端，负责鉴权、限流、数据库持久化、RAG/Agent 编排与 LLM 调用。
- `packages/shared`：跨端共享协议说明、JSON Schema 或类型约定。

## 2. 工程与安全红线
- 严禁将 `.env`、API Key、JWT Secret、数据库密码写入代码或提交到 Git；新增环境变量必须同步更新 `.env.example`。
- 改动保持最小，不顺手重构无关文件。
- 每次修改后端接口（路径、入参、出参、SSE 事件格式），必须同步更新前端调用处或契约文档。
- 只报告真实运行并观察到的测试/构建/接口验证结果，未运行的检查明确标为未验证。

## 3. 验证基线
- 后端：`pytest`（`apps/api/tests`）与 `/health` 实测。
- 前端：`npm run build` / `npm run lint`（或 `pnpm`）无报错，浏览器访问 `http://localhost:3000` 联调通过。
- 基础设施：`docker compose up -d` 后 `postgres` 与 `redis` 状态均为 `healthy`。
