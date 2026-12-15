# Shared Contracts

用于存放 `apps/web` 与 `apps/api` 之间的共享接口约定、SSE 事件结构定义或 JSON Schema。

## 创建用户

`POST /users`，JSON 请求：

```json
{"email":"learner@example.com","display_name":"学习者","password":"仅用于演示的密码"}
```

邮箱先去除首尾空白并转小写，最长 255；昵称去除首尾空白后为 1–100 字符；密码为 8–128 字符，不做 trim，通过 Argon2 哈希后保存。

成功返回 HTTP `201`，公开用户字段与数据库一致，不返回密码或哈希：

```json
{
  "user": {
    "id": "7b0e5e87-a75d-4282-ac60-1b4b6ceb452c",
    "email": "learner@example.com",
    "display_name": "学习者",
    "is_active": true,
    "created_at": "2026-12-09T03:00:00Z"
  },
  "request_id": "服务器生成的 UUID"
}
```

每次请求响应头包含 `X-Request-ID`，浏览器跨域可读取。错误响应也包含同一 `request_id`：重复邮箱 `409`，参数非法 `422`，数据库故障 `503`。`detail` 在 409/503 中为字符串，422 中为 `{loc,msg,type}` 数组，不包含原始输入。

仅当 `APP_ENV=development` 时，成功和错误响应附带 `trace` 数组。每项为 `{event,elapsed_ms,statement?}`；`elapsed_ms` 是从本次请求开始到该事件的累计毫秒数，不是单步耗时。`sql.execute` 是发送 SQL 的实际事件，仅有 SQL 模板，不包含绑定参数；`transaction.committed` 在提交成功后记录。时间线随响应返回，不是 SSE 实时流。非开发环境省略 `trace` 并关闭 SQL 轨迹日志。

注册成功同时签发 HttpOnly `SameSite=Lax` JWT Cookie。

## 认证与会话（Day 3）

### `POST /auth/login`

JSON 请求 `{"email":"learner@example.com","password":"..."}`（受基于 IP 的 Redis 限流保护，超限返回 HTTP `429` 与 `Retry-After`、`X-RateLimit-*` 响应头）。密码错误统一返回 HTTP `401`。

成功返回 HTTP `200` 并种下 `HttpOnly` JWT Cookie，同时返回：

```json
{
  "user": { "id": "...", "email": "...", "display_name": "...", "is_active": true, "created_at": "..." },
  "access_token": "jwt-token",
  "token_type": "bearer",
  "expires_in": 3600,
  "request_id": "服务器生成的 UUID"
}
```

### `GET /auth/me`

优先读取 `Authorization: Bearer <token>` 请求头，未提供时读取 `HttpOnly` Cookie；校验失败或未登录返回 HTTP `401`。成功返回 `{ "user": ..., "request_id": "..." }`。

### `POST /auth/logout`

清除登录 Cookie，返回 `{ "ok": true, "request_id": "..." }`。

## Token 用量统计（Day 3）

需登录（`401` 未登录拦截）且受按 `user_id` 计数的 Redis 限流保护（`429` + `Retry-After` / `X-RateLimit-*`）。

- `GET /usage/summary`：返回当前用户的聚合统计 `{ "summary": { "request_count", "prompt_tokens", "completion_tokens", "total_tokens", "by_model": [...] }, "request_id": "..." }`。
- `POST /usage/records`（`201`）：写入一条 `token_usage_logs` 记录，请求 `{"model": "gpt-4o-mini", "prompt_tokens": 100, "completion_tokens": 50}`，`total_tokens` 由后端计算落库。

## 会话持久化与 SSE 流式对话（Day 4）

所有接口均受 `require_authenticated_user` 保护（未登录返回 `401`，超限返回 `429`），并按 `current_user.id` 严格隔离数据（访问他人会话返回 `404`）。

- `GET /conversations`：按 `updated_at DESC` 返回当前用户会话列表及每条会话的 `message_count`。
- `POST /conversations`（`201`）：创建新会话，请求体可选 `{"title"?: "...", "model"?: "..."}`。
- `DELETE /conversations/{conversation_id}`：删除会话并级联删除消息，保留 `token_usage_logs` 账单记录（`conversation_id` 置空）。
- `GET /conversations/{conversation_id}/messages`：按时间顺序返回指定会话的历史消息。
- `POST /conversations/{conversation_id}/messages/stream`：
  - 请求体：`{"content": "...", "rag_enabled": false, "model"?: "..."}`
  - 响应：`Content-Type: text/event-stream`、`Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no`
  - SSE 事件约定：
    - `event: meta`：`{"request_id", "conversation_id", "conversation_title", "user_message_id", "model", "provider": "openai-compatible" | "mock", "rag_enabled", "citations": [...]}`
    - `event: delta`：`{"content": "增量文本片段"}`（多次推送）
    - `event: done`：`{"message_id", "conversation_id", "conversation_title", "model", "provider", "usage": {"prompt_tokens", "completion_tokens", "total_tokens"}, "chunk_count", "duration_ms", "request_id"}`
    - `event: error`：`{"detail": "错误信息", "request_id"}`
  - 行为说明：当 `.env` 中 `LLM_API_KEY` 留空时，自动回退到带 `provider: "mock"` 明确标记的本地模拟流；配置真实 Key 后直连 OpenAI 兼容 `/chat/completions` 接口。流结束或前端 `AbortController` 断流时，后端使用独立短事务落盘助手回复与真实 `TokenUsageLog`。

## 知识库文档与 `pgvector` RAG 检索（Day 5）

所有接口受 `require_authenticated_user` 保护并按 `current_user.id` 严格隔离：

- `GET /documents`：列出当前用户的已入库文档与切片数 `chunk_count`。
- `POST /documents`（`201`）：提交 `{"filename": "guide.md", "content": "...", "content_type": "text/markdown"}`（仅支持 `.md`/`.markdown`/`.txt`，最大 2 MB），后端按段落与重叠窗口切分、计算 768 维向量并写入 `documents` 与 `document_chunks`（HNSW 余弦索引）。配置 `EMBEDDING_API_BASE`（如本地 Ollama `http://localhost:11434/v1` + `embeddinggemma-2`，支持免 Key）或 `EMBEDDING_API_KEY` 时走 OpenAI 兼容 `/embeddings`，否则自动回退到 768 维确定性本地哈希向量（`embedding_provider: "local-hash"`），与对话模型的 `LLM_API_KEY`（如 DeepSeek）完全解耦。
- `DELETE /documents/{document_id}`：删除文档并级联删除全部 `document_chunks`。
- `POST /documents/search`：请求 `{"query": "...", "top_k": 3}`，返回按 `pgvector` 余弦相似度降序排列的 Top-K 切片（含 `filename`、`chunk_index`、`score`、`content`）。当对话开启 `rag_enabled: true` 时，自动召回并注入系统提示词，同时通过 SSE `meta.citations` 与持久化 `metadata_json.citations` 返回前端展示。

## PDF 与图片文档导入

保留上述文本 JSON 入库接口。新增接口同样要求登录并按当前用户隔离：

- `POST /documents/upload`：`multipart/form-data`，字段 `file`；支持 PDF、PNG、JPEG，最大 20 MiB。后端校验扩展名与文件签名，不信任客户端 MIME。成功返回 `202`、`{document, request_id?, trace?}`；此时 `document.status=pending`，不表示已经可检索。超大文件返回 `413`，非法文件返回 `422`。
- `GET /documents`：沿用现有列表；`status` 为 `pending/processing/ready/failed`，失败原因见 `error_message`，前端仅在有待处理任务时每 3 秒刷新。只有 ready 文档参与检索。
- `POST /documents/{id}/retry`：仅 failed 文档允许重试，成功返回 `202` 和 pending 文档；其他状态返回 `409`，缺失或其他用户文档返回 `404`。
- `GET /documents/{id}/source`：当前用户原文件，返回 PDF/PNG/JPEG 二进制，inline、`Cache-Control: private, no-store`；没有原文件或其他用户文档返回 `404`。PDF 引用链接可加 `#page=N`。
- `DELETE /documents/{id}`：沿用现有接口，并清理对应原文件和解析 JSON；删除处理中的文档不会被 worker 重新创建。

解析服务仅供后端调用：`POST /parse`（multipart 字段 `file`）返回 `{parser, page_count, blocks:[{page_number, block_type, content, bbox?}]}`。页码从 1 开始；`bbox=[x1,y1,x2,y2]` 是相对于该页渲染尺寸的比例坐标。PDF 最大 30 页，图片最大 2000 万像素；拒绝加密文件。进程推理超时默认 240 秒后终止并重建；忙碌时拒绝排队，返回 `503`；超时返回 `504`。

`/documents/search` 返回片段，以及 SSE `meta.citations`、历史消息 `metadata_json.citations` 向后兼容增加可空 `page_number`、`block_type`、`bbox`。文本导入的历史引用保持有效。正文按块切分，表格/公式保持整体；table 的完整 HTML 结构供检索和模型使用，公开引用 preview 转为可读文字，界面不执行 HTML。

## Persistent Agent：跨会话长期记忆与 HITL 断点审批（Day 5.5）

参考 LangChain《Building Persistent Agents》核心原语，基于 PostgreSQL + `pgvector` 实现无黑盒持久化状态：

- **长期记忆存储（Memory Store）**：
  - `GET /memories` / `POST /memories`（`201`）/ `DELETE /memories/{memory_id}`：按 `current_user.id` 隔离并向量化存入 `user_memories`（768 维 HNSW）。
  - 每次发消息时自动召回 Top-3 跨会话长期记忆并注入系统上下文，通过 SSE `meta.memories` 返回前端展示。
- **人工审批中断与断点恢复（HITL Interrupt & Resume）**：
  - 当检测到敏感写入工具意图（如「记住：…」→ `save_user_memory`、「保存到知识库：…」→ `save_knowledge_note`），后端写入 `agent_runs` 断点（`status: "waiting_approval"`），在 SSE 流中推送 `event: interrupt` 并立刻释放连接与算力。
  - `GET /agent/runs`：查看当前用户持久化的审批任务记录。
  - `POST /agent/runs/{run_id}/resume`：提交 `{"decision": "approved" | "rejected", "edited_content"?: "..."}` 从数据库断点恢复执行；重复提交返回 `409`。

## 健康与就绪检查

### `GET /health`（Liveness）

HTTP `200`：

```json
{
  "status": "ok",
  "service": "ai-fullstack-api",
  "env": "development",
  "timestamp": "2026-12-07T02:30:00+00:00"
}
```

### `GET /health/ready`（Readiness）

PostgreSQL 与 Redis 均连通时返回 HTTP `200`，任一不可用时返回 HTTP `503`：

```json
{
  "status": "ok",
  "service": "ai-fullstack-api",
  "env": "development",
  "timestamp": "2026-12-07T02:30:00+00:00",
  "checks": {
    "postgres": "ok",
    "redis": "ok"
  }
}
```

降级示例（HTTP `503`）：

```json
{
  "status": "degraded",
  "service": "ai-fullstack-api",
  "env": "development",
  "timestamp": "2026-12-07T02:30:00+00:00",
  "checks": {
    "postgres": "error: ConnectionRefusedError",
    "redis": "ok"
  }
}
```
