export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export type TraceStep = {
  event: string;
  elapsed_ms: number;
  statement?: string;
};

export type PublicUser = {
  id: string;
  email: string;
  display_name: string | null;
  is_active: boolean;
  created_at: string;
};

export type ValidationDetail = {
  loc: (string | number)[];
  msg: string;
  type?: string;
};

export type ApiResult = {
  request_id?: string;
  trace?: TraceStep[];
  user?: PublicUser;
  detail?: string | ValidationDetail[];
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
};

export type Conversation = {
  id: string;
  title: string;
  model: string;
  updatedAt: string;
  messages: ChatMessage[];
};

export type HealthSnapshot = {
  checks: Record<string, string> | null;
  error: boolean;
  checking: boolean;
};

export const TRACE_STAGE_LABELS: Record<string, [string, string]> = {
  "request.received": ["后端收到 HTTP 请求", "main.py · observe_request"],
  "validation.passed": ["参数校验通过", "users.py · UserCreate"],
  "validation.failed": ["参数校验未通过", "main.py · validation_error"],
  "password.hashed": ["密码已转换为 Argon2 哈希", "users.py · password_hash.hash"],
  "session.added": ["用户对象加入 Session", "users.py · session.add"],
  "sql.execute": ["向 PostgreSQL 发送 SQL", "db/session.py · trace_sql"],
  "session.flushed": ["INSERT 已执行，等待提交", "users.py · session.flush"],
  "transaction.committed": ["事务提交完成", "users.py · session.commit"],
  "transaction.rolled_back": ["事务已回滚", "users.py · session.rollback"],
  "transaction.rollback_failed": ["数据库连接不可用，回滚未完成", "users.py · session.rollback"],
  "email.conflict": ["邮箱已存在，取消创建", "users.py · create_user"],
  "response.ready": ["公开用户资料准备返回", "users.py · UserRead"],
  "response.error": ["返回错误响应", "main.py · http_error"],
};
