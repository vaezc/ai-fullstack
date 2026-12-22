export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export function isDevModeAllowed(): boolean {
  const explicit = process.env.NEXT_PUBLIC_ENABLE_DEV_MODE;
  if (explicit === "true") return true;
  if (explicit === "false") return false;
  return process.env.NODE_ENV !== "production";
}

export type ViewMode = "chat" | "knowledge" | "tickets" | "memory";

export type TraceStep = {
  event: string;
  elapsed_ms: number;
  statement?: string;
};

export type UserRole = "employee" | "approver" | "admin";

export type PublicUser = {
  id: string;
  email: string;
  display_name: string | null;
  role?: UserRole | string;
  is_active: boolean;
  created_at: string;
};

export type UsageByModel = {
  model: string;
  request_count: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

export type UsageSummary = {
  request_count: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  by_model: UsageByModel[];
};

export type ValidationDetail = {
  loc: (string | number)[];
  msg: string;
  type?: string;
};

export type TokenUsage = {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

export type ChatCitation = {
  chunk_id: string;
  document_id: string;
  filename: string;
  chunk_index: number;
  score: number;
  preview: string;
  page_number?: number | null;
  block_type?: string | null;
  bbox?: number[] | null;
  vector_score?: number | null;
  lexical_score?: number | null;
  vector_rank?: number | null;
  lexical_rank?: number | null;
  retrieval_mode?: string;
};

export type AgentToolStep = {
  step: number;
  tool_call_id: string;
  tool_name: string;
  status: "running" | "completed" | "error" | string;
  summary: string;
  duration_ms?: number;
};

export type ContextBudget = {
  max_tokens: number;
  used_tokens: number;
  system_tokens: number;
  memory_tokens: number;
  rag_tokens: number;
  history_tokens: number;
  dropped_memory_count: number;
  dropped_rag_count: number;
  dropped_history_count: number;
  utilization_pct: number;
};

export type ComparisonTableWidgetSpec = {
  id: string;
  type: "comparison_table";
  title: string;
  subtitle?: string | null;
  columns: string[];
  rows: { label: string; values: string[]; highlight?: boolean }[];
  footnote?: string | null;
  _status?: "streaming" | "complete";
};

export type ChecklistWidgetSpec = {
  id: string;
  type: "checklist";
  title: string;
  description?: string | null;
  items: { id: string; label: string; detail?: string | null; checked?: boolean }[];
  _status?: "streaming" | "complete";
};

export type CalculatorWidgetSpec = {
  id: string;
  type: "calculator";
  title: string;
  description?: string | null;
  currency: string;
  fields: {
    id: string;
    label: string;
    kind: "slider" | "select";
    min?: number;
    max?: number;
    step?: number;
    default: number;
    unit?: string;
    options?: { label: string; value: number }[];
  }[];
  formula: {
    label: string;
    qty_field?: string;
    rate_field?: string;
    extra_per_unit?: number;
    extra_label?: string | null;
  };
  action?: { label: string; prompt_template: string } | null;
  _status?: "streaming" | "complete";
};

export type ActionCardWidgetSpec = {
  id: string;
  type: "action_card";
  title: string;
  description: string;
  badge?: string | null;
  actions: { label: string; prompt: string; style?: "primary" | "secondary" }[];
  _status?: "streaming" | "complete";
};

export type GenerativeUiWidget =
  | ComparisonTableWidgetSpec
  | ChecklistWidgetSpec
  | CalculatorWidgetSpec
  | ActionCardWidgetSpec;

export type KnowledgeDocument = {
  id: string;
  filename: string;
  content_type: string;
  file_size: number;
  status: string;
  error_message?: string | null;
  chunk_count: number;
  created_at: string;
  updated_at: string;
};

export type RetrievedChunk = {
  chunk_id: string;
  document_id: string;
  filename: string;
  chunk_index: number;
  content: string;
  score: number;
  page_number?: number | null;
  block_type?: string | null;
  bbox?: number[] | null;
  vector_score?: number | null;
  lexical_score?: number | null;
  vector_rank?: number | null;
  lexical_rank?: number | null;
  retrieval_mode?: string;
};

export type UserMemory = {
  id: string;
  category: string;
  content: string;
  source_conversation_id?: string | null;
  created_at: string;
  updated_at: string;
};

export type TicketStatus =
  | "pending_approval"
  | "open"
  | "in_progress"
  | "resolved"
  | "rejected"
  | "cancelled";

export type TicketScope = "mine" | "pending_approval" | "all";

export type TicketTimelineEvent = {
  action: string;
  actor_name: string;
  actor_role?: string;
  at: string;
  note?: string | null;
};

export type ServiceTicket = {
  id: string;
  ticket_no: string;
  category: "it_support" | "hr_service" | "admin_request" | string;
  priority: "low" | "normal" | "high" | "urgent" | string;
  title: string;
  description: string;
  status: TicketStatus | string;
  requester_id?: string;
  requester_name?: string;
  requester_email?: string | null;
  approver_id?: string | null;
  approver_name?: string | null;
  assignee_id?: string | null;
  assignee_name?: string | null;
  approval_comment?: string | null;
  approved_at?: string | null;
  conversation_id?: string | null;
  agent_run_id?: string | null;
  timeline?: TicketTimelineEvent[];
  created_at: string;
  updated_at: string;
};

export type RecalledMemory = {
  id: string;
  category: string;
  content: string;
  score: number;
};

export type AgentInterrupt = {
  run_id: string;
  status: "waiting_approval" | "completed" | "rejected" | string;
  tool_name: string;
  tool_args: Record<string, unknown>;
  reason: string;
  decision?: "approved" | "rejected";
};

export type AgentRun = {
  id: string;
  conversation_id: string;
  status: string;
  pending_tool_name?: string | null;
  pending_tool_args?: Record<string, unknown> | null;
  decision?: string | null;
  result_summary?: string | null;
  created_at: string;
  updated_at: string;
};

export type BackendConversation = {
  id: string;
  title: string;
  model: string | null;
  created_at: string;
  updated_at: string;
  message_count: number;
};

export type BackendMessage = {
  id: string;
  conversation_id: string;
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  metadata_json?: {
    model?: string;
    provider?: "openai-compatible" | "mock";
    rag_enabled?: boolean;
    aborted?: boolean;
    usage?: TokenUsage;
    citations?: ChatCitation[];
    interrupt?: AgentInterrupt;
    memories?: RecalledMemory[];
    tool_steps?: AgentToolStep[];
    context_budget?: ContextBudget;
    ui_widgets?: GenerativeUiWidget[];
  } | null;
  created_at: string;
};

export type ApiResult = {
  request_id?: string;
  trace?: TraceStep[];
  user?: PublicUser;
  summary?: UsageSummary;
  conversation?: BackendConversation;
  conversations?: BackendConversation[];
  messages?: BackendMessage[];
  message?: BackendMessage;
  document?: KnowledgeDocument;
  documents?: KnowledgeDocument[];
  results?: RetrievedChunk[];
  memory?: UserMemory;
  memories?: UserMemory[];
  run?: AgentRun;
  created_memory?: UserMemory | null;
  created_document?: KnowledgeDocument | null;
  created_ticket?: ServiceTicket | null;
  ticket?: ServiceTicket;
  tickets?: ServiceTicket[];
  scope?: TicketScope;
  page?: number;
  page_size?: number;
  total?: number;
  total_pages?: number;
  status_counts?: Record<string, number>;
  pending_approval_count?: number;
  created_count?: number;
  skipped_count?: number;
  embedding_provider?: string;
  ok?: boolean;
  detail?: string | ValidationDetail[];
  provider?: "openai-compatible" | "mock";
  model?: string;
  chunk_count?: number;
  usage?: TokenUsage;
};

export type RequestLogEntry = {
  id: string;
  method: string;
  path: string;
  status: number;
  durationMs: number;
  timestamp: string;
  requestSummary: Record<string, unknown>;
  result: ApiResult;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt: string;
  requestLogId?: string;
  ragEnabled?: boolean;
  provider?: "openai-compatible" | "mock";
  model?: string;
  usage?: TokenUsage;
  citations?: ChatCitation[];
  memories?: RecalledMemory[];
  toolSteps?: AgentToolStep[];
  contextBudget?: ContextBudget;
  uiWidgets?: GenerativeUiWidget[];
  interrupt?: AgentInterrupt;
  streaming?: boolean;
  aborted?: boolean;
};

export type Conversation = {
  id: string;
  title: string;
  model: string;
  updatedAt: string;
  messages: ChatMessage[];
  persisted?: boolean;
  messagesLoaded?: boolean;
  messageCount?: number;
};

export type HealthSnapshot = {
  checks: Record<string, string> | null;
  error: boolean;
  checking: boolean;
};

export const TRACE_STAGE_LABELS: Record<string, [string, string]> = {
  "request.received": ["后端收到 HTTP 请求", "main.py · observe_request"],
  "validation.passed": ["参数校验通过", "routers/users.py · UserCreate"],
  "validation.failed": ["参数校验未通过", "main.py · validation_error"],
  "password.hashed": ["密码已转换为 Argon2 哈希", "core/security.py · password_hash"],
  "session.added": ["用户对象加入 Session", "routers/users.py · session.add"],
  "sql.execute": ["向 PostgreSQL 发送 SQL", "db/session.py · trace_sql"],
  "session.flushed": ["INSERT 已执行，等待提交", "routers/users.py · session.flush"],
  "transaction.committed": ["事务提交完成", "routers/users.py · session.commit"],
  "transaction.rolled_back": ["事务已回滚", "routers/users.py · session.rollback"],
  "transaction.rollback_failed": ["数据库连接不可用，回滚未完成", "routers/users.py · session.rollback"],
  "email.conflict": ["邮箱已存在，取消创建", "routers/users.py · create_user"],
  "response.ready": ["公开用户资料准备返回", "routers/users.py · UserRead"],
  "response.error": ["返回错误响应", "main.py · http_error"],
  "auth.verified": ["JWT 鉴权通过", "core/deps.py · get_current_user"],
  "auth.rejected": ["JWT 鉴权失败", "core/deps.py · get_current_user"],
  "auth.login_succeeded": ["登录成功，已签发 HttpOnly Cookie", "routers/auth.py · login"],
  "auth.login_failed": ["邮箱或密码校验失败", "routers/auth.py · login"],
  "auth.logged_out": ["已退出登录并清除 Cookie", "routers/auth.py · logout"],
  "rate_limit.checked": ["Redis 限流计数校验", "core/rate_limit.py · check_rate_limit"],
  "rate_limit.exceeded": ["触发 Redis 限流拦截 (429)", "core/rate_limit.py · check_rate_limit"],
  "rate_limit.bypassed": ["Redis 不可用，限流降级放行", "core/rate_limit.py · check_rate_limit"],
  "usage.recorded": ["Token 用量已写入数据库", "routers/usage.py · create_usage_record"],
  "usage.summarized": ["Token 用量聚合统计完成", "routers/usage.py · read_usage_summary"],
  "conversation.created": ["新会话已写入 PostgreSQL", "routers/chat.py · create_conversation"],
  "conversation.listed": ["已拉取当前用户历史会话列表", "routers/chat.py · list_conversations"],
  "conversation.deleted": ["会话已删除（用量账单已保留）", "routers/chat.py · delete_conversation"],
  "messages.listed": ["已加载该会话历史消息", "routers/chat.py · list_messages"],
  "chat.stream.started": ["已建立 SSE 流式连接", "routers/chat.py · stream_message"],
  "chat.stream.completed": ["SSE 流式输出完成并已落库", "routers/chat.py · stream_message"],
  "chat.stream.aborted": ["前端中止 SSE 流式生成", "lib/api.ts · AbortController"],
  "chat.stream.error": ["SSE 流式输出遇到错误", "routers/chat.py · stream_message"],
  "document.ingested": ["文档已完成分块并写入 pgvector", "routers/documents.py · ingest_document"],
  "document.listed": ["已拉取当前用户知识库文档列表", "routers/documents.py · list_documents"],
  "document.deleted": ["文档与全部向量切片已级联删除", "routers/documents.py · delete_document"],
  "rag.searched": ["pgvector 余弦相似度 Top-K 召回完成", "routers/documents.py · search_documents"],
  "rag.hybrid_searched": ["Hybrid 混合检索（pgvector + BM25 RRF）召回完成", "routers/documents.py · search_documents"],
  "context.budgeted": ["Context Engineering Token 预算裁剪完成", "services/context_budget.py · assemble_budgeted_context"],
  "mcp.request": ["收到 MCP JSON-RPC 2.0 请求", "routers/mcp.py · mcp_http_endpoint"],
  "memory.listed": ["已拉取跨会话长期记忆", "routers/agent.py · list_memories"],
  "memory.created": ["长期记忆已向量化并写入 pgvector", "routers/agent.py · create_memory"],
  "memory.deleted": ["长期记忆已删除", "routers/agent.py · delete_memory"],
  "agent.runs.listed": ["已拉取 Agent 断点审批记录", "routers/agent.py · list_agent_runs"],
  "agent.run.resumed": ["已从数据库断点恢复 Agent 执行", "routers/agent.py · resume_agent_run"],
  "ticket.listed": ["已拉取企业服务工单列表", "routers/tickets.py · list_tickets"],
  "ticket.created": ["工单已提交并进入审批队列", "routers/tickets.py · create_ticket"],
  "ticket.reviewed": ["审批人已完成工单审批", "routers/tickets.py · review_ticket"],
  "ticket.updated": ["工单受理状态已更新", "routers/tickets.py · update_ticket_status"],
};
