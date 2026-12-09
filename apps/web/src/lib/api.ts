import type { ApiResult, RequestLogEntry } from "./types";

type RawApiResult = ApiResult & {
  access_token?: string;
};

export function createId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function sanitizeApiResult(raw: RawApiResult): ApiResult {
  const { access_token: _token, ...safeFields } = raw;
  return safeFields;
}

export function formatApiError(
  result: ApiResult,
  fallback: string,
  retryAfter: string | null = null
): string {
  const detail = result.detail;
  if (typeof detail === "string") {
    return retryAfter ? `${detail}（请在 ${retryAfter} 秒后重试）` : detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => `${String(item.loc.at(-1) ?? "参数")}：${item.msg}`)
      .join("；");
  }
  return fallback;
}

export async function postJsonWithLog(options: {
  url: string;
  path: string;
  body: Record<string, unknown>;
  requestSummary: Record<string, unknown>;
}): Promise<{
  response: Response;
  result: ApiResult;
  logEntry: RequestLogEntry;
}> {
  const started = performance.now();
  const response = await fetch(options.url, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options.body),
  });
  const rawResult: RawApiResult = await response.json();
  const result = sanitizeApiResult(rawResult);
  const durationMs = Math.round(performance.now() - started);

  const logEntry: RequestLogEntry = {
    id: createId("log"),
    method: "POST",
    path: options.path,
    status: response.status,
    durationMs,
    timestamp: new Date().toISOString(),
    requestSummary: options.requestSummary,
    result,
  };

  return { response, result, logEntry };
}
