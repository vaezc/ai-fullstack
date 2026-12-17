# ai-fullstack 质量修复交接

更新日期：2026-12-10。本文是当前交接真源，原 `/tmp/opencode/handoff-ai-fullstack-2026-12-10.md` 仅保留入口指针。

## 接手顺序

1. 读取根目录 `AGENTS.md`，执行 `git status --short --branch` 和 `git log -3 --oneline`，核对现场是否仍与本文一致。
2. 读取[独立审查报告](../reviews/2026-12-10-independent-review.md)及下面的修复映射。审查报告记录历史发现，不能直接作为当前未修清单。
3. 用 `git show a781f6e`、`git show 0df54c9` 阅读修复；比较基点为 `7b81161`。按实际任务继续处理剩余事项，不重新实施已存在的修复。

完成本轮接续准备的标准：能区分已修问题、独立复核结果、上一执行者记录和未验证范围，并重新确认当前分支与工作区。

## 当前状态与修复映射

仓库 `/home/vae/person/ai-fullstack`，分支 `main`。本次文档修订前核对：HEAD 为 `0df54c9`，本地相对跟踪引用 `origin/main` 领先 2 个提交，只有 `docs/` 未跟踪。未执行远端刷新；此前交接记录为代码尚未 push，本轮也未 push。

原审查报告最终有 **10 项问题**：第 2–4 节的 S1–S3、F1–F3、U1–U3 共 9 项，以及第 5 节收尾新增的 N1。相关修复已经包含在两个提交中：

| 问题 | 已提交的处理 | 提交 |
|---|---|---|
| S1 登录限流信任不可信 XFF | 生产 Nginx 覆盖 XFF；保留应用侧既有代理契约 | `a781f6e` |
| S2 回复保存失败仍发正常 done | 持久化失败发 SSE error，不再报告正常结束 | `a781f6e` |
| S3 并发审批重复执行 | 对 AgentRun 使用 `SELECT ... FOR UPDATE`，后续请求读取终态并返回 409 | `a781f6e` |
| F1 跨账号知识库草稿残留 | KnowledgePanel 以用户 ID 为 key 重挂载 | `0df54c9` |
| F2 删除当前会话不加载剩余历史 | 明确计算剩余会话、切换活动 ID 并加载历史 | `0df54c9` |
| F3 刷新后审批卡片恢复挂起 | 同事务同步原 interrupt 消息的 metadata 终态 | `0df54c9` |
| U1 小屏历史入口消失 | 小屏保留可滚动会话列表 | `0df54c9` |
| U2 长会话不定位最新消息 | ScrollArea `stickToEnd` 与 controller | `0df54c9` |
| U3 审批和删除失败无可见反馈 | 增加就地或系统消息错误反馈 | `0df54c9` |
| N1 模型工具调用使用未定义 Session 工厂 | `_persist_hitl_interrupt` 改用 `async_session_factory`，并增加语义工具调用测试 | `a781f6e` |

`a781f6e` 同时包含先前未提交的语义化 HITL 后端改动（chat/agent/llm services），不是只有三处安全修复。`0df54c9` 包含前端修复、UI 调整及 F3 的后端状态同步。`routers/agent.py` 和 `tests/test_persistent_agent.py` 跨两个提交；回滚或改写历史前，须核对 S3 与 F3 的代码块，不能把它们当成完全独立文件。

以上是提交内容及现有测试支撑的修复映射，不等同于所有设备、真实模型和生产部署已经重新验收。

## 验证来源与边界

### 本聊天已独立复核

在 HEAD `0df54c9` 上实际运行：

| 命令 | 实际结果 |
|---|---|
| `cd apps/api && .venv/bin/pytest -q` | **26 passed**；有已有 Starlette/httpx 弃用警告 |
| `npm --workspace apps/web test` | **15 passed** |
| `npm --workspace apps/web run typecheck` | 退出码 0 |

另已读取两个提交的 diff，确认 N1 使用现有 Session 工厂，S1 代理头覆盖、S3 行锁、F3 终态同步等改动存在。本次仅修订文档，没有再次运行上述项目测试。

### 上一修复执行者的记录，本聊天未独立重跑

- `npm run web:build`：记录为退出码 0，仍有 SWC 锁文件补丁联网失败告警。不能据此称构建“无告警”，也不能未诊断便归为纯环境问题。
- Nginx：记录为把配置包入 `http {}` 后，使用 `nginx:1.27-alpine nginx -t` 通过；这只说明配置语法，不代表真实代理和限流链路验收。
- S2、S3、F1、F2、F3：记录为破坏修复后测试变红、恢复修复后变绿。当前交接未提供这些反向验证的完整独立日志，本聊天未重演，后续 AI 不应声称自己已验证。

### 仍未完成的验收

生产 Docker 冷启动、真实 Nginx 网络路径的限流验证、`scripts/load_test.py` 压测、真实付费模型、修复后完整浏览器回归和全设备兼容性。原审查报告第 **7** 节记录其审查边界，第 **8** 节为附件；第 **6** 节才是四项静态风险和改进建议。

## 剩余四项

### 1. 旧库向量迁移：四项中已明确的旧数据风险

`apps/api/alembic/versions/0002_embedding_768_dims.py:22` 使用 `ALTER ... TYPE vector(768) USING NULL`。旧库含有非 NULL 的 1536 维向量时，升级会将这些向量清空；文档可能仍为 ready，而 RAG 查询排除 NULL 向量，造成静默漏检。空库不存在这类已有向量被清空的问题。

这是**剩余四项中明确影响已有数据的风险**，不是对全项目风险的穷尽判断，也不是当前数据库已经受损的结论。

后续实施前区分：

- **尚未执行 0002 的旧库：** 先核对版本和存量数据，设计迁移、文档状态与重嵌入方案。
- **已经执行 0002 的库：** 仅修改旧迁移不会再次执行或恢复已清空向量，需要增量补救或明确的重嵌入入口。文本仍保留时可据其重新计算向量；不要承诺恢复原向量数值。
- **若引入新状态：** 当前 `apps/api/app/models/document.py` 的 CHECK 约束只允许 `pending/processing/ready/failed`。不能直接写入 `stale/reindex_needed`；应在新增迁移中同步约束，并核对后端契约、检索条件和前端展示。

验收应在隔离测试库证明：含旧向量的文档经过升级后，要么具备有效新向量，要么明确处于可见的待重建/失败状态，并能完成重嵌入；不能保留 ready 却静默不召回。该测试不得连接生产库。本文没有实施迁移或重嵌入，也不授权自动改动存量库。

### 2. 大组件可维护性

`apps/web/src/components/workspace/workspace-shell.tsx` 集中管理认证、会话、文档、记忆、SSE、审批和调试日志。若用户要求重构，先建立身份切换、会话删除/切换、流式取消和审批恢复的行为测试，再拆分 Hook；保持接口和行为不变。仅凭文件较长，不应自行启动大范围重构。

### 3. Markdown 与代码块

2026-12-10 已按用户反馈接入 `react-markdown` 与 `remark-gfm`：助手正文支持标题、加粗、列表、引用、链接、行内/围栏代码和表格；用户输入保持原文，现有引用与审批卡片保持独立。实现位于 `apps/web/src/components/workspace/message-markdown.tsx`，样式沿用深浅色主题变量，代码块和表格可在自身区域横向滚动。关闭原始 HTML，保留解析库默认的 URL 过滤。

验证：新增 4 项消息渲染回归测试，前端全部 19 项测试及 `typecheck` 通过；隔离目录生产构建退出码为 0，但仍出现既有 SWC 锁文件补丁提示及补丁下载超时。浏览器使用隔离上下文和模拟历史响应验证了桌面深色排版、引用区域、手机宽度下代码块横向滚动及页面无横向溢出；没有为此调用真实 LLM。代码复制与语法高亮未在本次范围内。

### 4. lint 与 SWC 锁文件

`apps/web/package.json` 没有独立 lint 脚本，不能报告 lint 已通过。SWC 缺失依赖/补丁联网告警的根因尚待独立诊断；先检查锁文件中的平台可选依赖，再决定补齐锁文件、重新安装或其他最小处理，不预设只能重装 Next，也不顺手升级主版本。

## 必须保持的边界

- **S1 的依据是可信代理边界。** 生产 Compose 不 publish API 端口；入口 Nginx 以 `$remote_addr` 覆盖 XFF，应用当前读取首地址。保持这组已实现的入口契约；如果 API 暴露方式、代理拓扑或可信代理集合改变，应一起重新设计地址解析并更新测试。测试使用 XFF 区分 key 只是实现细节，不能作为拒绝安全修正的理由。不能脱离代理拓扑随意调整取 IP 顺序。
- **F3 的终态同步保持在同一事务中。** 更新 AgentRun 时同步原 interrupt 消息，避免数据库终态和刷新后的卡片状态冲突。
- **测试环境差异。** `apps/web/src/test/setup.ts` 为 jsdom 补了 `Element.prototype.scrollTo`。调整 ScrollArea 测试时先核对它；补丁通过不能代替真实浏览器滚动验收。
- **凭据与 Git。** `.env` 只由应用配置加载，人工检查只报告存在性和脱敏信息；不打印、不复制到文档、不提交。Git 推送须有用户明确授权。本轮没有提交、推送、改写或重新拆分两个现有提交。

## 文档保存与 Git 状态

- 正式交接：`docs/handoffs/2026-12-10-quality-fixes.md`。仓库内文件持久保存在当前工作区，不再依赖 `/tmp`。
- 旧入口：`/tmp/opencode/handoff-ai-fullstack-2026-12-10.md` 只指向正式文件，避免维护两份正文。
- 导航：[docs/README.md](../../README.md)。原审查报告和附件仍在 `docs/archive/reviews/`。
- **当前 docs 仍未跟踪、未提交。** 将文档放入仓库目录不等于已经版本化；切换机器、克隆或 Git 推送不会自动带走它们。需要跨机器交接时，应明确纳入版本控制或单独交付正式文档、审查报告及所引用的必要附件。本次文档修订没有执行 git add/commit/push。

## 常用命令与技能

从仓库根目录执行：

```bash
git status --short --branch
git show a781f6e
git show 0df54c9
(cd apps/api && .venv/bin/pytest -q)
npm --workspace apps/web run typecheck
npm --workspace apps/web test
npm run web:build
docker compose ps
```

`web:build` 与开发服务共享输出目录时先安排隔离构建或协调服务，避免争用 `.next`。只有需要启动缺失的本地基础设施时才使用 `docker compose up -d`。

按接手环境实际技能清单选择：排查可用 `diagnosing-bugs` / `systematic-debugging`，回归可用 `tdd` / `test-driven-development`，拆分模块可用 `codebase-design`；修改 UI SDK 控件前读取安装版本的 SDK 文档。`improve-codebase-architecture`、`handoff` 等名称若不存在，不应假装已经加载。CLI 委派授权不等于 Herdr 授权；Herdr 仅在用户明确要求且环境可用时使用。委派后的结论仍由主审独立核对。
