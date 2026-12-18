# 云端低成本 24×7 部署指南（Vercel + Zeabur/Railway + Neon + Upstash）

本指南面向**对外公开展示 Demo** 场景，采用最省钱且免运维的拆分架构：

| 组件 | 托管平台 | 说明 |
| --- | --- | --- |
| **前端 (`apps/web`)** | **Vercel** | Next.js 官方托管，免费档自带 HTTPS 与全球 CDN |
| **后端 (`apps/api`)** | **Zeabur / Railway / Fly.io** | 仅跑 1 个轻量 FastAPI 容器（自动执行 Alembic 迁移） |
| **数据库 (PostgreSQL + `pgvector`)** | **Neon** | 原生支持 `pgvector` 扩展，免费档够演示使用 |
| **Redis** | **Upstash** | Serverless Redis，免费档够限流使用 |

> **范围说明**：该方案支持完整展示 **SSE 流式对话、Markdown/TXT 知识库 RAG、跨会话长期记忆、HITL 断点审批、鉴权/限流/Token 账单与 Developer Mode**。不包含重内存的本地 PaddleOCR 容器（如需云端 PDF/图片解析，请使用 4C8G 服务器运行 `docker-compose.prod.yml` 或接入云端 OCR API）。

---

## Step 1：在 Neon 创建数据库（PostgreSQL + `pgvector`）

1. 登录 [Neon](https://neon.tech) 新建项目（地区建议选新加坡 `ap-southeast-1`，与后端同区延迟最低）。
2. 在 Dashboard 复制 **Connection string**（形如 `postgresql://user:pass@ep-xxx.aws.neon.tech/neondb?sslmode=require`）。
3. **直接粘贴使用即可**：本项目已内置连接串规范化，会自动将 `postgresql://` 转为 `postgresql+asyncpg://` 并转换 `sslmode` 参数，且首次启动 API 时会自动执行 `CREATE EXTENSION IF NOT EXISTS vector` 与全部 Alembic 迁移。

---

## Step 2：在 Upstash 创建 Redis

1. 登录 [Upstash](https://upstash.com) 新建一个 Redis 数据库（地区同样选新加坡）。
2. 复制标准 Redis 连接串（以 `rediss://default:<password>@<host>:6379` 开头）。
3. 本项目 `Redis.from_url(...)` 原生支持 `rediss://` TLS 连接；即使 Redis 偶发不可达也会自动 fail-open 降级放行，不会导致接口报错。

---

## Step 3：在 Zeabur（或 Railway）部署后端 `apps/api`

以 **Zeabur** 为例（Railway 操作完全一致）：

1. 新建项目 → 从 GitHub 导入本仓库 `ai-fullstack`。
2. 服务配置：
   - **构建方式**：Dockerfile
   - **Dockerfile 路径**：`apps/api/Dockerfile`
   - **Build Context（构建根目录）**：仓库根目录 `.`（不要改成 `apps/api`，因为 Dockerfile 内 `COPY apps/api/...` 基于仓库根）
   - **健康检查路径**：`/health`（容器已自动适配平台注入的 `PORT` 环境变量）
3. 在服务 **Variables / 环境变量** 中填入以下配置：

| 变量名 | 示例值 / 说明 |
| --- | --- |
| `APP_ENV` | `production` |
| `DATABASE_URL` | Step 1 复制的 Neon 连接串 |
| `REDIS_URL` | Step 2 复制的 Upstash `rediss://...` 连接串 |
| `JWT_SECRET` | 用 `openssl rand -hex 32` 生成的 64 位随机串（必须 ≥ 32 字符） |
| `AUTH_COOKIE_SECURE` | `true`（HTTPS 必须开启） |
| `AUTH_COOKIE_SAMESITE` | **`none`**（**关键**：跨站 `vercel.app` → 后端域名必须为 `none`，否则浏览器会拦截登录 Cookie） |
| `CORS_ORIGINS` | Step 4 拿到的 Vercel 前端域名，例如 `https://your-demo.vercel.app`（多个域名用逗号分隔） |
| `LLM_API_BASE` | 例如 `https://api.deepseek.com` |
| `LLM_API_KEY` | 你的真实 API Key（建议在服务商后台设置消费上限） |
| `LLM_MODEL` | 例如 `deepseek-flash` |
| `EMBEDDING_API_BASE` | 可选：云端 OpenAI 兼容 Embedding 地址（需输出 **768 维**）；留空则自动回退 `local-hash` |
| `EMBEDDING_API_KEY` | 可选：对应 Embedding API Key |
| `EMBEDDING_MODEL` | 可选：对应 Embedding 模型名 |
| `RATE_LIMIT_AUTH_REQUESTS` | `10`（可按公网防刷需求调低） |
| `RATE_LIMIT_API_REQUESTS` | `30`（可按公网防刷需求调低） |
| `REGISTER_INVITE_CODE` | 推荐设置（如 `demo-2026`）：配置后注册必须填邀请码，防陌生人批量注册 |
| `RATE_LIMIT_LLM_REQUESTS` | `5`（每用户每分钟最多发起 5 次对话） |
| `LLM_DAILY_USER_LIMIT` | `20`（每用户每日最多 20 次对话，按 UTC 自然日重置） |
| `LLM_DAILY_GLOBAL_LIMIT` | `200`（全站每日总熔断上限，防多账号并发刷量） |
| `LLM_MAX_INPUT_CHARS` | `2000`（单条提问最大字符数） |
| `LLM_MAX_OUTPUT_TOKENS` | `1024`（单次模型输出 `max_tokens` 上限） |
| `DOCUMENT_ASYNC_UPLOAD_ENABLED` | `false`（云端精简版无 OCR worker，关闭后前端优雅提示仅开放文本/Markdown 导入） |

4. 部署完成后，在平台绑定或生成公开 HTTPS 域名（如 `https://ai-fullstack-api.zeabur.app`）。

---

## Step 4：在 Vercel 部署前端 `apps/web`

1. 登录 [Vercel](https://vercel.com) → **Add New Project** → 导入本仓库 `ai-fullstack`。
2. 在 **Configure Project** 中设置：
   - **Framework Preset**：Next.js（自动识别）
   - **Root Directory**：点击 Edit 选择 **`apps/web`**
3. 在 **Environment Variables** 中添加：
   - `NEXT_PUBLIC_API_BASE_URL` = Step 3 的后端 HTTPS 域名（**末尾不加 `/`**，例如 `https://ai-fullstack-api.zeabur.app`）
   - 生产构建默认关闭并隐藏「开发者模式」（如需临时在生产排错，可额外设置 `NEXT_PUBLIC_ENABLE_DEV_MODE=true`）
4. 点击 **Deploy**，拿到前端域名（例如 `https://ai-fullstack-demo.vercel.app`）。
5. **回到 Step 3 后端环境变量**，将 `CORS_ORIGINS` 更新为实际的 Vercel 前端域名并重启后端服务。

---

## Step 5：上线后 3 分钟验收

1. **检查后端与云数据库/Redis 连通性**：
   ```bash
   curl -s https://你的后端域名/health/ready
   ```
   预期返回：`{"status":"ok","env":"production","checks":{"postgres":"ok","redis":"ok"}}`。
2. **检查跨站登录 Cookie**：
   - 打开 `https://你的前端域名`，注册并登录账号；
   - 按 `F5` 刷新页面，确认登录态仍然保持（说明 `AUTH_COOKIE_SAMESITE=none` + `AUTH_COOKIE_SECURE=true` + `CORS_ORIGINS` 生效）。
3. **检查核心功能**：
   - 发一条对话，确认 SSE 逐字流式输出正常；
   - 在「知识库」粘贴一段文本或上传 `.md`/`.txt`，回到对话开启知识库检索并验证引用命中；
   - 发送「记住：我偏好简洁中文回复」，点击审批卡片「批准执行」，新建会话验证长期记忆生效；
   - 确认生产页面侧边栏不显示「开发者模式」开关，且注册弹窗按后端 `REGISTER_INVITE_CODE` 自动展示邀请码输入框。
