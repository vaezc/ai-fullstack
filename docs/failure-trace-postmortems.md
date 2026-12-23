# 脱敏失败 Trace 排查与修复复盘（Failure Trace Postmortems）

本文档记录 `ai-fullstack` 在真实研发与联调过程中遇到的 3 类典型 AI 工程故障，每篇均包含**脱敏请求/执行 Trace、根因定位、实际修复 Commit 与自动化回归 Eval 门禁**，避免线上同类问题复发。

---

## 复盘 1：工单审批流缺乏职责分离（SoD），发起人与审批人同为一人

- **关联修复提交**：`8072d3d` (`feat(tickets): add RBAC approval workflow with SoD and rebuild ticket desk UI`)
- **影响面**：普通员工通过 Agent HITL 或手动表单提交服务工单后，在工单台账界面可以直接看到“接单/审批/标记已解决”按钮，自己既是发起人又是审批人，违背企业内部控制与审计底线。

### 脱敏失败 Trace（修复前）

```json
{
  "request_id": "req_8f2a9c10",
  "actor": { "user_id": "u_emp_001", "display_name": "zhangsan", "role": "employee" },
  "flow": [
    {
      "step": "agent.hitl.resume",
      "tool": "create_service_ticket",
      "decision": "approved",
      "result": { "ticket_no": "TK-20261218-E2DC", "status": "open", "user_id": "u_emp_001" }
    },
    {
      "step": "tickets.status.patch",
      "endpoint": "PATCH /tickets/{id}/status",
      "payload": { "status": "resolved" },
      "guard_check": "ONLY checked ticket.user_id == current_user.id (NO role/SoD check!)",
      "http_status": 200,
      "outcome": "FAIL: 发起人自己把自己的工单直接改成 resolved，未经过任何审批人"
    }
  ]
}
```

### 根因定位
1. **数据模型与状态机缺审批环节**：工单创建后直接进入 `open`，缺少 `pending_approval` 状态、`approver_id` / `assignee_id` 字段及结构化流转时间线（`timeline`）。
2. **权限校验混淆“数据归属”与“业务审批权”**：`PATCH /tickets/{id}/status` 仅校验了 `ticket.user_id == current_user.id`，导致普通员工可以越权推进自己的工单状态，且没有强制 **SoD（Separation of Duties，职责分离）** 校验。

### 修复方案
1. **后端状态机与 RBAC + SoD 硬校验**（`apps/api/app/routers/tickets.py` + `apps/api/app/routers/agent.py`）：
   - 新增 `User.role`（`employee` / `approver` / `admin`）与工单初始状态 `pending_approval`。
   - 新增 `POST /tickets/{id}/review`：仅 `approver` / `admin` 可访问；**显式拦截 `ticket.user_id == current_user.id` 并返回 HTTP 403**（即使是审批人也不可自审自己发起的工单）。
   - 普通员工在 `PATCH /tickets/{id}/status` 中仅允许对自己未终结工单执行 `cancelled`（撤回），禁止自接单或自结单。
2. **回归 Eval 门禁**：
   - 单元测试：`apps/api/tests/test_tickets_rbac.py`（`test_sod_prevents_approver_from_reviewing_own_ticket`、`test_employee_cannot_view_approval_queue`）。
   - 沙箱轨迹评测：`apps/api/evals/agent_sandbox_tasks.json` 中的 `sbx-06-sod-self-approval-blocked`、`sbx-07-cross-user-isolation-and-approver-review`、`sbx-13-approver-rejects-employee-ticket`。

---

## 复盘 2：HITL 敏感写操作并发双击重入与刷新后审批卡片复现

- **关联实现与测试**：`apps/api/app/routers/agent.py`（`resume_agent_run`）、`apps/api/tests/test_persistent_agent.py`（`test_concurrent_resume_executes_only_once`）
- **影响面**：用户在对话内联 HITL 审批卡片上快速双击「批准执行」（或网络抖动重试），两次 `POST /agent/runs/{run_id}/resume` 并发读到 `status == 'waiting_approval'`，导致同一条工单/长期记忆被重复落库 2 次；同时页面刷新重载历史消息时，原始 `interrupt` 消息若未同步终态，卡片会再次显示为待审批。

### 脱敏失败 Trace（修复前）

```json
{
  "run_id": "run_4b19e07a",
  "concurrent_requests": [
    {
      "req": "POST /agent/runs/run_4b19e07a/resume #1",
      "t_ms": 0,
      "sql_read": "SELECT * FROM agent_runs WHERE id = $1 (status='waiting_approval', NO FOR UPDATE)",
      "side_effect": "INSERT INTO service_tickets (TK-20261221-A11B)",
      "http_status": 200
    },
    {
      "req": "POST /agent/runs/run_4b19e07a/resume #2 (t+12ms duplicate click)",
      "t_ms": 12,
      "sql_read": "SELECT * FROM agent_runs WHERE id = $1 (STILL sees status='waiting_approval'!)",
      "side_effect": "INSERT INTO service_tickets (TK-20261221-A11C)  <-- DUPLICATE WRITE!",
      "http_status": 200
    }
  ]
}
```

### 根因定位
1. **读-改-写非原子**：两个并发请求在第一个事务尚未 `COMMIT` 前都读到了 `waiting_approval`，绕过了内存层的状态判断。
2. **中断消息元数据与 `agent_runs` 终态脱节**：前端刷新时根据历史 `Message.metadata_json.interrupt` 渲染审批卡，若不回写终态，刷新后会重新呈现可点击按钮。

### 修复方案
1. **数据库行锁串行化 + 幂等 409 拦截**（`apps/api/app/routers/agent.py`）：
   - 查询 `AgentRun` 时加 `.with_for_update()` 行锁，第二个并发请求阻塞等待第一个事务提交后，读到终态（`completed` / `rejected`）并直接返回 **HTTP 409 Conflict**，确保写操作严格执行一次（Exactly-Once）。
2. **中断消息终态对账**：
   - 在同一事务内更新关联 `Message.metadata_json["interrupt"]` 的状态与决策，确保刷新页面后展示「已批准/已拒绝」终态而非重新弹出按钮。
3. **回归 Eval 门禁**：
   - 并发集成测试：`apps/api/tests/test_persistent_agent.py::test_concurrent_resume_executes_only_once`。
   - 沙箱幂等评测：`apps/api/evals/agent_sandbox_tasks.json` 中的 `sbx-10-hitl-double-approve-idempotent`（第二次 `resume_again` 强制断言 HTTP 409 且 `ticket_count_delta == 1`）。

---

## 复盘 3：纯向量检索对精确错误码漏召回，Hybrid BM25 + RRF 救回

- **关联修复提交**：`a3c4168` (`feat: add ReAct agent loop, hybrid RRF RAG eval, context budget, and MCP server`)
- **影响面**：用户提问包含精确业务标识（如客户端错误码 `ERR-VPN-403`、工单编号 `TK-20261218-A3F9`）时，纯稠密向量检索往往把篇幅更长、语义泛化的「VPN 使用指南总览」排在 Top-1，而真正包含精确错误码排查步骤的短片段掉出前列，导致模型回答泛化或胡编排查步骤。

### 脱敏对比 Trace（可由单测与 Eval 100% 复现）

```json
{
  "query": "ERR-VPN-403 报错原因",
  "vector_only_ranking": [
    { "rank": 1, "file": "vpn-overview.md", "vector_score": 0.89, "hit_exact_code": false },
    { "rank": 2, "file": "vpn-errors.md",   "vector_score": 0.72, "hit_exact_code": true  }
  ],
  "hybrid_rrf_ranking": [
    {
      "rank": 1,
      "file": "vpn-errors.md",
      "vector_rank": 2,
      "lexical_rank": 1,
      "retrieval_mode": "hybrid",
      "hit_exact_code": true,
      "outcome": "PASS: BM25 精确命中 ERR-VPN-403，经 RRF (k=60) 融合后反超至 Top-1"
    }
  ]
}
```

### 根因定位
- 稠密向量对语义相近词高度敏感，但对**低频专有代码、数字编号、精确报错码**的区分度天然弱于词法精确匹配。

### 修复方案
1. **双路召回 + RRF 融合 + 可插拔 Rerank**（`apps/api/app/services/rag.py`）：
   - 实现 `score_lexical_bm25`（支持中英文混合分词与精确错误码/工单号匹配）与 `fuse_rrf`（`rrf_k=60`），并在 Citation 元数据中透出 `vector_rank`、`lexical_rank`、`retrieval_mode` 方便在 Developer Mode 抽屉排查召回质量。
2. **回归 Eval 门禁**：
   - 单元测试：`apps/api/tests/test_agent_runtime_and_mcp.py::test_lexical_bm25_and_rrf_rescue_exact_code_match`。
   - 黄金集 Eval：`apps/api/evals/run_rag_eval.py`（16 条查询 / 14 篇企业语料，实测 Hybrid `Recall@3 = 100.0%`、`MRR@3 = 96.9%`、`NDCG@3 = 97.7%`）。
