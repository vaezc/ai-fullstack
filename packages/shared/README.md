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
