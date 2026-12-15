# 注册链路实现计划

> 使用 `superpowers:executing-plans` 在当前会话逐项执行。用户已明确要求创建页面，不重复请求方案批准。

**目标：** 从真实浏览器注册，观察 HTTP、后端、SQL、事务与数据库记录。

**架构：** 首页调用 `POST /users`；沿用现有表。ContextVar 收集真实事件，开发环境附带轨迹。

**技术：** Vercel UI SDK React、FastAPI、pwdlib Argon2、SQLAlchemy async、PostgreSQL。

**设计：** `docs/superpowers/specs/2026-12-09-user-registration-design.md`。

## 约束和重点

不打印密码和 SQL 参数；错误响应不包含原始输入；提交后才能报告成功；409 回滚；邮箱规范化、输入校验、生产调试关闭有测试；不推送、不删除已有数据。

## 任务

- [x] 后端：先添加 `tests/test_users.py` 并观察 404 失败；新增 `app/users.py`、`app/observability.py`，修改入口、数据库监听和依赖；验证 `{user, request_id, trace?}` 契约及 409/422。
- [x] 前端：先对现有首页编写表单测试并观察失败；新增注册表单、样式、测试配置；使用 SDK 原生控件，展示真实请求响应和轨迹；验证 agent 能操作。
- [x] 文档与实测：同步 shared 契约和 README；完整测试、typecheck、build；浏览器提交后比对 Network、日志和 SQL 客户端，复测重复邮箱与移动宽度。

## 执行记录

- 基线：工作区干净；后端 3 passed，已有 Starlette/httpx 弃用警告。
- 本地 PostgreSQL 5433、Redis 健康，迁移为 `0001_initial_schema`。
- 决定：在当前工作区执行，不新增工作树，不提交或推送。
- 后端最终 10 passed；前端最终 5 passed，包含真实组件的人工输入、agent 填写和提交、必填校验、重复邮箱展示。
- 独立审查发现的生产轨迹开关与数据库拒绝连接契约问题，均先复现测试失败，再修复通过。
- 浏览器发现 UI SDK beta.24 的可选 WebMCP `registerTools` 假定返回 Promise，与当前浏览器的 void 返回值不兼容。已用回归测试复现并去掉可选工具自动注册，保留 SDK 组件与 agent bridge。
- 浏览器注册返回 201：用户 `db3629a7-7a21-4ff4-9d7b-142209bb3260`，请求 `21317eb1-dda4-4d42-9726-dc3e3e3272f2`。PostgreSQL 客户端查到同一用户，Argon2 类型检查为真；后端日志编号及阶段与响应一致。
- 同邮箱第二次提交返回 409，未发生 INSERT。390px 宽度文档宽度也是 390px，无横向溢出；Tab 顺序为邮箱、密码、显示按钮、创建按钮、重新检测。重新导航后浏览器无 error/warn。
- 已有依赖审计风险：Next.js moderate、其 PostCSS 依赖 high，npm 建议跨主版本升级到 Next 16；不在本轮范围内。构建存在两个 npm lockfile 的根目录推断提示；未删除已有 app lockfile。
