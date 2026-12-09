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

export type SseEvent = {
  event: string;
  data: Record<string, unknown>;
};

function parseSseBlock(block: string): SseEvent | null {
  const lines = block.split(/\r?\n/);
  let eventName = "message";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim() || "message";
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trim());
    }
  }

  if (dataLines.length === 0) return null;
  try {
    const parsed = JSON.parse(dataLines.join("\n"));
    if (parsed && typeof parsed === "object") {
      return { event: eventName, data: parsed as Record<string, unknown> };
    }
  } catch {
    return null;
  }
  return null;
}

export async function streamSsePost(options: {
  url: string;
  body: Record<string, unknown>;
  signal: AbortSignal;
  onEvent: (event: SseEvent) => void;
}): Promise<{
  ok: boolean;
  status: number;
  requestId: string | null;
  retryAfter: string | null;
  errorResult?: ApiResult;
}> {
  const response = await fetch(options.url, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(options.body),
    signal: options.signal,
  });

  const requestId = response.headers.get("X-Request-ID");
  const retryAfter = response.headers.get("Retry-After");

  if (!response.ok) {
    let errorResult: ApiResult = {};
    try {
      const raw: RawApiResult = await response.json();
      errorResult = sanitizeApiResult(raw);
    } catch {
      errorResult = { detail: `请求失败（HTTP ${response.status}）` };
    }
    return {
      ok: false,
      status: response.status,
      requestId: errorResult.request_id ?? requestId,
      retryAfter,
      errorResult,
    };
  }

  if (!response.body) {
    const text = await response.text();
    for (const block of text.split(/\r?\n\r?\n/)) {
      const parsed = parseSseBlock(block.trim());
      if (parsed) options.onEvent(parsed);
    }
    return { ok: true, status: response.status, requestId, retryAfter };
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() ?? "";

      for (const block of parts) {
        const parsed = parseSseBlock(block.trim());
        if (parsed) options.onEvent(parsed);
      }
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const block of buffer.split(/\r?\n\r?\n/)) {
        const parsed = parseSseBlock(block.trim());
        if (parsed) options.onEvent(parsed);
      }
    }
  } finally {
    reader.releaseLock();
  }

  return { ok: true, status: response.status, requestId, retryAfter };
}
