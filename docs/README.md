# 项目文档入口

欢迎使用 `ai-fullstack` 项目文档。仓库根目录 [`README.md`](../README.md) 提供项目定位、架构与快速启动说明。

## 部署与工程文档

- [云端低成本 24×7 部署指南](deploy-cloud.md)：Vercel + Zeabur/Railway + Neon (`pgvector`) + Upstash Redis 拆分部署步骤与环境变量清单。
- [Eval 基准与延迟成本报告](benchmarks.md)：70 题评测集、延迟与成本实测记录。
- [失败链路复盘记录](failure-trace-postmortems.md)：Agent 轨迹异常与修复复盘。

## 归档说明

`docs/archive/` 为历史研发、交接与独立审查归档，保留当时的设计、实现计划与验证证据，供追溯历史决策与问题背景使用；其中结论不代表当前代码状态。

- [PDF 与图片解析实施及本地验收](archive/handoffs/2026-12-14-document-parsing.md)：接口、模型比较、真实链路证据及未验证范围。
- [质量修复交接](archive/handoffs/2026-12-10-quality-fixes.md)：包含两个修复提交、10 项问题的修复映射、验证来源和剩余事项。
- [独立审查报告](archive/reviews/2026-12-10-independent-review.md)：保留历史发现、复现方法和截图；当前修复状态见交接文档。
- `archive/superpowers/`：此前阶段的设计与实现计划，作为对应阶段的历史材料使用。
