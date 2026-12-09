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
    - `event: meta`：`{"request_id", "conversation_id", "conversation_title", "user_message_id", "model", "provider": "openai-compatible" | "mock", "rag_enabled"}`
    - `event: delta`：`{"content": "增量文本片段"}`（多次推送）
    - `event: done`：`{"message_id", "conversation_id", "conversation_title", "model", "provider", "usage": {"prompt_tokens", "completion_tokens", "total_tokens"}, "chunk_count", "duration_ms", "request_id"}`
    - `event: error`：`{"detail": "错误信息", "request_id"}`
  - 行为说明：当 `.env` 中 `LLM_API_KEY` 留空时，自动回退到带 `provider: "mock"` 明确标记的本地模拟流；配置真实 Key 后直连 OpenAI 兼容 `/chat/completions` 接口。流结束或前端 `AbortController` 断流时，后端使用独立短事务落盘助手回复与真实 `TokenUsageLog`。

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
