# 文档解析实施计划

> **面向执行者：** 使用 superpowers:executing-plans 按任务执行，保留当前工作区已有改动。

**目标：** 让 PDF、图片经本地解析后进入现有知识库，并能够追溯原文页码。

**架构：** 独立解析服务 + 数据库持久化任务 worker；复用 documents 状态与 document_chunks 元数据。前端新增二进制上传与状态刷新。

**技术栈：** FastAPI、PaddleOCR、PyMuPDF、SQLAlchemy、Next.js。

**设计：** ../specs/2026-12-14-document-parsing-design.md

## 全局约束

保留文本入库接口和现有用户改动；文件最大 20 MiB、PDF 最大 30 页；原文件仅本用户可见；OCR不调用外部托管解析；问答沿用用户配置的LLM并发送检索片段；不提交凭据、不推送 Git。

## 审查重点

错误类型和超大图片不得拖垮推理；重启可恢复；用户切换不泄露文档；删除处理中任务不会复活；页码必须贯穿检索和历史消息。

## 任务

- [x] 1. 在 `apps/parser` 建独立模型环境、服务及三种样本的比较脚本；实际运行并记录模型版本、耗时、识别内容与不可用原因。
- [x] 2. 新增后端解析客户端、私有文件存储和 worker；测试块切分、空结果、失败/重试、删除竞争及用户隔离。新增 `/documents/upload`、`/{id}/source`、`/{id}/retry`，保留原 JSON 接口。
- [x] 3. 扩展 `rag.py`、schema、chat citations 及前端 types；验证页码/坐标与表格完整性。
- [x] 4. 修改知识库上传、轮询、失败反馈及引用链接；前端测试覆盖实际 File/FormData、处理中到就绪、错误与用户切换。
- [x] 5. 更新 `.env.example`、Compose、共享契约与 README；执行 pytest、前端测试/typecheck/build、健康与浏览器联调，记录真实证据。

## 执行记录与取舍

实现与本地验收完成，证据见 `docs/handoffs/2026-12-14-document-parsing.md`。本轮保留已有工作区，创建独立分支而未创建新worktree，避免遗漏用户未提交功能；未提交、未推送。

环境取舍：CPU本地推理，关闭本机不兼容的oneDNN；Ollama未运行时，仅验收进程临时使用local-hash，聊天仍为真实LLM，不改.env。合成资料只验证链路，不作为准确率承诺。

后续补充：已启动现有Ollama容器，撤掉API/worker临时覆盖；实际验证768维embedding、三类文件入库检索与真实问答通过，演示文档已重新计算Ollama向量。当前预览按原.env运行。

独立审查Important已修复：受监督推理子进程硬超时，阻塞测试撤去终止逻辑确实变红，恢复变绿。Minor暂留：延迟响应跨账号返回的专项前端测试。原文件/删除竞争和后端隔离、草稿切换已有测试。

最终测试：后端36、parser3、前端23均通过；typecheck/build通过。生产容器、GPU、真实业务资料与系统文件选择器未自动验收；详见报告。
