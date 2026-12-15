# Standards 审查

基点：`4cd19372a5364153d453f764310c358f6b01b32a`；HEAD：`7b81161`。覆盖新增后端鉴权、限流、聊天 SSE、RAG、HITL、数据库模型/迁移与生产部署配置；未修改业务代码。

## 摘要（规范轴）

1. **P1：登录 IP 限流可以被调用者伪造请求头绕过。** `apps/api/app/core/rate_limit.py:109-113` 无条件取 `X-Forwarded-For` 第一个地址；生产 `infra/nginx/nginx.conf:29` 通过 `$proxy_add_x_forwarded_for` 保留调用者提供的前缀。真实请求来源相同，只需轮换该前缀即获得新的 Redis 计数器，违背 `packages/shared/README.md:40` 对登录基于 IP 限流的约定。

2. **P2：SSE 回复保存失败仍返回成功结束。** `apps/api/app/routers/chat.py:427-430` 吞掉落库异常，随后发 `done`、`message_id:null`；用户看到正常完成，刷新后助手回复消失，TokenUsageLog 也漏记。违背 `README.md:79` 与共享契约第85行的两段持久化约定。应将持久化失败作为明确失败返回并保留错误日志，不能静默成功。

3. **P2：HITL 同一审批并发提交会重复执行。** `apps/api/app/routers/agent.py:167-175` 普通 SELECT 后检查状态，没有行锁或条件更新；随后等待 Embedding，两个请求可同时看到 `waiting_approval`，各插入一条记忆/文档并返回成功。违背 `packages/shared/README.md:106` 的重复提交 `409` 约定。应使用数据库原子状态迁移或锁保证只有一个请求取得执行权。

三项为实际行为缺陷，不是 Fowler smell 的个人风格判断。未追加代码气味条目。

## 详细复现证据

### 1. 伪造地址绕过登录限流

执行生产 `make_ip_rate_limit` 依赖，Redis 替换为仅在内存计数的 fake；同一个 `Request.client=('172.18.0.5',1234)`，模拟生产 Nginx 将真实来源 `198.51.100.40` 追加到请求头尾部。将 limit 设2：

- 前三次均发送 `X-Forwarded-For: 203.0.113.1, 198.51.100.40`，结果 `[200,200,429]`。
- 接着只改前缀为 `203.0.113.2`、`203.0.113.3`，结果 `[200,200]`。
- 观察 Redis key 为 `rate_limit:auth_login:203.0.113.1`、`.2`、`.3`。

未发真实登录、未写 Redis。这里的 200 表示依赖允许通过，非整个登录接口认证成功。网络穿透 Nginx 的复现未做；配置保留用户前缀为静态确认。注册 `/users` 当前没有该限流依赖，因此此条仅指登录。

### 2. 数据库保存失败被当作正常完成

直接执行生产 `_stream_and_persist_reply`，将 `stream_chat_completion` 替换为生成一个 `LLMStreamChunk(delta='test reply')`，将 `_persist_assistant_result` 替换为抛 `OSError('simulated DB outage')`；请求断开检查固定返回 False。观察完整事件顺序：

```text
meta -> delta(content='test reply') -> done(message_id=null, usage.total_tokens=8)
```

没有 `error` 事件。未写数据库、未调用模型。代码会同时吞掉 `_persist_assistant_result` 中消息与账单所在事务失败，因此该失败下两者都没有保存。

### 3. 并发批准同一断点

直接并发执行两个真实 `resume_agent_run`；两个隔离 fake session 各返回同一 run 的 `waiting_approval` 快照，真实 UserMemory/AgentRun/Message 模型与 Pydantic 返回 schema 保留。`embed_texts` 使用 asyncio.Event 屏障，确保两请求均通过状态检查后再继续；fake flush/commit 模拟成功并统计新增实体。

观察：`returned_statuses=['completed','completed']; memory_insertions=2`。

这验证了应用层竞态执行路径；未对真实 PostgreSQL 做并发写入。生产 SELECT 没有锁，数据库也没有对 `metadata_json.run_id` 或 run 与输出的关系施加唯一约束，故并发请求可以持有相同状态快照并重复创建实体。顺序重复提交的既有集成测试不能覆盖此路径。

## 其他静态风险（未计入摘要）

`apps/api/alembic/versions/0002_embedding_768_dims.py:22` 使用 `USING NULL`，升级时会清除所有已存在的文档向量，而文档状态仍为 ready；`search_user_chunks` 排除 NULL 向量，且无旧文档重嵌入入口。SQL 行为静态确认，未执行迁移；Day2 基点是否有任何实际旧文档数据未验证，交主审裁量是否单列 P2。

## 验收对照

- 已完成：读取当前 AGENTS、审查技能、README、共享契约；核对 diff stat、提交列表与未跟踪文件。
- 已完成：指定后端与部署范围只读审查；三项隔离复现实验真实运行，退出码0，已明确模拟边界。
- 部分完成：租户隔离实现已静态检查（会话/文档/记忆/审批按 user_id 过滤），未重新运行全量接口隔离测试。
- 未做：全量 pytest、生产构建、真实浏览器、真实 PostgreSQL 并发、Docker冷启动、真实 Nginx网络调用、真实LLM调用。本子任务未将它们报告为通过。
- 额外改动：仅本授权目录中的审查报告，无业务文件改动；无提交、推送、服务启停。
