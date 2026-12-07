# Shared Contracts

用于存放 `apps/web` 与 `apps/api` 之间的共享接口约定、SSE 事件结构定义或 JSON Schema。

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
