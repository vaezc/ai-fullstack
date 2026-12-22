import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createAgent } from "@ui-sdk/react/agent";
import { afterEach, expect, test, vi } from "vitest";
import HomePage from "@/app/page";
import { THEME_STORAGE_KEY, colorScheme } from "@/lib/theme";

const agent = createAgent();
const password = "Lesson-password-42!";
const mockUser = {
  id: "7b0e5e87-a75d-4282-ac60-1b4b6ceb452c",
  email: "learner@example.com",
  display_name: "学习者",
  is_active: true,
  created_at: "2026-12-09T03:00:00Z",
};
const success = {
  user: mockUser,
  request_id: "request-from-server",
  trace: [
    {
      event: "sql.execute",
      elapsed_ms: 12,
      statement: "INSERT INTO users (...) VALUES (...)",
    },
    { event: "transaction.committed", elapsed_ms: 15 },
  ],
};
const emptyUsage = {
  summary: {
    request_count: 0,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    by_model: [],
  },
  request_id: "usage-empty",
};

type FetchHandlers = {
  users?: { status: number; body: unknown };
  me?: { status: number; body: unknown };
  login?: { status: number; body: unknown; headers?: Record<string, string> };
  logout?: { status: number; body: unknown };
  usageSummary?: { status: number; body: unknown };
  conversations?: { status: number; body: unknown };
  createConversation?: { status: number; body: unknown };
  deleteConversation?: { status: number; body: unknown };
  messages?: { status: number; body: unknown };
  streamSse?: string[];
  documents?: { status: number; body: unknown };
  ingestDocument?: { status: number; body: unknown };
  deleteDocument?: { status: number; body: unknown };
  searchDocuments?: { status: number; body: unknown };
  memories?: { status: number; body: unknown };
  createMemory?: { status: number; body: unknown };
  resumeRun?: { status: number; body: unknown };
};

function createSseResponse(chunks: string[], requestId = "stream-req-1") {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      "X-Request-ID": requestId,
    },
  });
}

function setupFetch(
  status = 201,
  body: unknown = success,
  overrides: FetchHandlers = {}
) {
  const fetcher = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const target = String(url);
    const method = (init?.method ?? "GET").toUpperCase();
    if (target.endsWith("/users")) {
      const cfg = overrides.users ?? { status, body };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/auth/me")) {
      const cfg = overrides.me ?? {
        status: 401,
        body: { detail: "未登录", request_id: "me-401" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/auth/login")) {
      const cfg = overrides.login ?? {
        status: 200,
        body: {
          user: mockUser,
          access_token: "secret-jwt-token-value",
          token_type: "bearer",
          expires_in: 3600,
          request_id: "login-req-1",
          trace: [{ event: "auth.login_succeeded", elapsed_ms: 9 }],
        },
      };
      return new Response(JSON.stringify(cfg.body), {
        status: cfg.status,
        headers: cfg.headers,
      });
    }
    if (target.endsWith("/auth/logout")) {
      const cfg = overrides.logout ?? {
        status: 200,
        body: { ok: true, request_id: "logout-req-1" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/usage/summary")) {
      const cfg = overrides.usageSummary ?? { status: 200, body: emptyUsage };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/messages/stream") && method === "POST") {
      const chunks = overrides.streamSse ?? [
        'event: meta\ndata: {"request_id":"stream-req-1","conversation_id":"conv-server-1","conversation_title":"解释一下 SSE","model":"gpt-4o-mini","provider":"mock","rag_enabled":true}\n\n',
        'event: delta\ndata: {"content":"SSE 是基于 HTTP 的"}\n\n',
        'event: delta\ndata: {"content":"单向流式推送协议。"}\n\n',
        'event: done\ndata: {"message_id":"msg-ai-1","conversation_id":"conv-server-1","conversation_title":"解释一下 SSE","model":"gpt-4o-mini","provider":"mock","usage":{"prompt_tokens":30,"completion_tokens":18,"total_tokens":48},"chunk_count":2,"duration_ms":25,"request_id":"stream-req-1"}\n\n',
      ];
      return createSseResponse(chunks);
    }
    if (target.endsWith("/messages") && method === "GET") {
      const cfg = overrides.messages ?? {
        status: 200,
        body: {
          conversation: {
            id: "conv-server-1",
            title: "历史会话",
            model: "gpt-4o-mini",
            created_at: "2026-12-09T03:00:00Z",
            updated_at: "2026-12-09T03:00:00Z",
            message_count: 0,
          },
          messages: [],
          request_id: "msgs-req-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/conversations") && method === "GET") {
      const cfg = overrides.conversations ?? {
        status: 200,
        body: { conversations: [], request_id: "convs-req-1" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/conversations") && method === "POST") {
      const cfg = overrides.createConversation ?? {
        status: 201,
        body: {
          conversation: {
            id: "conv-server-1",
            title: "新对话",
            model: "gpt-4o-mini",
            created_at: "2026-12-09T03:00:00Z",
            updated_at: "2026-12-09T03:00:00Z",
            message_count: 0,
          },
          request_id: "conv-create-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.includes("/conversations/") && method === "DELETE") {
      const cfg = overrides.deleteConversation ?? {
        status: 200,
        body: {
          ok: true,
          conversation_id: "conv-server-1",
          request_id: "conv-del-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/documents/search") && method === "POST") {
      const cfg = overrides.searchDocuments ?? {
        status: 200,
        body: {
          query: "pgvector HNSW",
          embedding_provider: "local-hash",
          results: [
            {
              chunk_id: "chunk-1",
              document_id: "doc-1",
              filename: "pgvector-guide.md",
              chunk_index: 0,
              content: "pgvector 使用 HNSW 余弦索引加速 1536 维检索。",
              score: 0.87,
            },
          ],
          request_id: "search-req-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/documents") && method === "GET") {
      const cfg = overrides.documents ?? {
        status: 200,
        body: { documents: [], request_id: "docs-list-1" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/documents") && method === "POST") {
      const cfg = overrides.ingestDocument ?? {
        status: 201,
        body: {
          document: {
            id: "doc-1",
            filename: "pgvector-guide.md",
            content_type: "text/markdown",
            file_size: 128,
            status: "ready",
            chunk_count: 1,
            created_at: "2026-12-09T03:00:00Z",
            updated_at: "2026-12-09T03:00:00Z",
          },
          embedding_provider: "local-hash",
          request_id: "doc-ingest-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.includes("/documents/") && method === "DELETE") {
      const cfg = overrides.deleteDocument ?? {
        status: 200,
        body: { ok: true, document_id: "doc-1", request_id: "doc-del-1" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/memories") && method === "GET") {
      const cfg = overrides.memories ?? {
        status: 200,
        body: { memories: [], request_id: "mem-list-1" },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.endsWith("/memories") && method === "POST") {
      const cfg = overrides.createMemory ?? {
        status: 201,
        body: {
          memory: {
            id: "mem-1",
            category: "preference",
            content: "优先用 TypeScript 示例",
            created_at: "2026-12-09T03:00:00Z",
            updated_at: "2026-12-09T03:00:00Z",
          },
          embedding_provider: "local-hash",
          request_id: "mem-create-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    if (target.includes("/agent/runs/") && target.endsWith("/resume") && method === "POST") {
      const cfg = overrides.resumeRun ?? {
        status: 200,
        body: {
          run: {
            id: "run-1",
            conversation_id: "conv-server-1",
            status: "completed",
            pending_tool_name: "save_user_memory",
            decision: "approved",
            created_at: "2026-12-09T03:00:00Z",
            updated_at: "2026-12-09T03:00:00Z",
          },
          message: {
            id: "msg-resumed-1",
            conversation_id: "conv-server-1",
            role: "assistant",
            content: "已批准并从断点恢复执行：这条信息已写入你的跨会话长期记忆。",
            created_at: "2026-12-09T03:00:01Z",
          },
          created_memory: {
            id: "mem-hitl-1",
            category: "preference",
            content: "优先用 TypeScript 示例",
            created_at: "2026-12-09T03:00:01Z",
            updated_at: "2026-12-09T03:00:01Z",
          },
          request_id: "resume-req-1",
        },
      };
      return new Response(JSON.stringify(cfg.body), { status: cfg.status });
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } })
    );
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

async function openRegisterDialog(person: ReturnType<typeof userEvent.setup>) {
  const registerButtons = await screen.findAllByRole("button", {
    name: "注册账号",
  });
  await person.click(registerButtons[0]);
  await screen.findByLabelText("昵称");
}

async function fillRegisterForm(person: ReturnType<typeof userEvent.setup>) {
  await person.type(screen.getByLabelText("昵称"), "学习者");
  await person.type(screen.getByLabelText("邮箱"), "learner@example.com");
  await person.type(screen.getByLabelText("密码", { exact: true }), password);
}

async function enableDevMode(person: ReturnType<typeof userEvent.setup>) {
  const toggle = screen.getByLabelText("开发者模式");
  if (toggle.getAttribute("aria-checked") !== "true") {
    await person.click(toggle);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  Reflect.deleteProperty(document, "modelContext");
  colorScheme.set("system");
  localStorage.clear();
  document.documentElement.removeAttribute("data-color-scheme");
});

test("renders clean user-facing AI workspace by default and reveals dev tools when dev mode enabled", async () => {
  setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  expect(screen.getByLabelText("输入消息")).toBeTruthy();
  expect(screen.getByRole("button", { name: "新建对话" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "对话" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "知识库" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "记忆" })).toBeTruthy();
  expect(document.body.textContent).not.toContain("学习实验室");
  expect(document.body.textContent).not.toContain("从一次注册，看见完整链路");
  expect(screen.queryByText("服务就绪")).toBeNull();
  expect(screen.queryByRole("button", { name: /链路调试/ })).toBeNull();

  await enableDevMode(person);
  expect(await screen.findByText("服务就绪")).toBeTruthy();
  expect(screen.getByRole("button", { name: /链路调试/ })).toBeTruthy();
});

test("registers via dialog, logs event into chat, and inspects trace in drawer without exposing password", async () => {
  const fetcher = setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await fillRegisterForm(person);
  await person.click(screen.getByRole("button", { name: "创建账号" }));

  expect(
    await screen.findByText(/欢迎，学习者（learner@example\.com）！账号已创建并自动登录。/)
  ).toBeTruthy();

  const request = fetcher.mock.calls.find(([url]) =>
    String(url).endsWith("/users")
  );
  expect(request?.[1]?.method).toBe("POST");
  expect(request?.[1]?.credentials).toBe("include");
  expect(JSON.parse(String(request?.[1]?.body))).toEqual({
    email: "learner@example.com",
    display_name: "学习者",
    password,
    role: "employee",
  });

  expect(screen.queryByRole("button", { name: "查看请求链路" })).toBeNull();
  await enableDevMode(person);
  await person.click(screen.getByRole("button", { name: "查看请求链路" }));
  expect(await screen.findByText("request-from-server")).toBeTruthy();
  expect(screen.getByText("INSERT INTO users (...) VALUES (...)")).toBeTruthy();
  expect(document.body.textContent).not.toContain(password);
});

test("keeps dialog open and shows duplicate-email alert with request_id on 409", async () => {
  setupFetch(409, {
    detail: "这个邮箱已经注册，请更换邮箱。",
    request_id: "duplicate-request",
    trace: [],
  });
  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await fillRegisterForm(person);
  await person.click(screen.getByRole("button", { name: "创建账号" }));

  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("这个邮箱已经注册");
  expect(alert.textContent).toContain("duplicate-request");
  expect(screen.queryByText(/账号已创建并自动登录/)).toBeNull();
});

test("required registration fields validate before making POST /users request", async () => {
  const fetcher = setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await person.click(screen.getByRole("button", { name: "创建账号" }));

  expect(await screen.findByText("请填写昵称。")).toBeTruthy();
  expect(
    fetcher.mock.calls.filter(([url]) => String(url).endsWith("/users"))
  ).toHaveLength(0);
});

test("prompts guest to log in on chat submission, supports new conversation and knowledge tab", async () => {
  setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  const composer = screen.getByLabelText("输入消息");
  await person.type(composer, "帮我解释一下 pgvector HNSW 索引");
  await person.click(screen.getByRole("button", { name: "发送" }));

  expect(
    await screen.findByText(/请先登录或注册账号，再开始对话/)
  ).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "新建对话" }));
  expect(await screen.findByText("你好，今天想处理什么？")).toBeTruthy();

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  expect(await screen.findByText("我的知识库")).toBeTruthy();
  expect(screen.getByText("沉淀你的专属资料")).toBeTruthy();

  await person.click(screen.getByRole("tab", { name: "记忆" }));
  expect(await screen.findByText("个人记忆")).toBeTruthy();
  expect(screen.getByText("让 AI 记住你的偏好与习惯")).toBeTruthy();
});

test("UI SDK agent discovers controls and renders when native WebMCP returns void", async () => {
  setupFetch();
  Object.defineProperty(document, "modelContext", {
    configurable: true,
    value: {
      registerTool() {},
      unregisterTool() {},
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await waitFor(() => expect(screen.getByLabelText("邮箱")).toBeTruthy());

  const entries = agent
    .snapshot()
    .filter((entry) => !entry.offPage && entry.component !== "more");
  const labels = entries.map((entry) => entry.label);
  for (const label of ["昵称", "邮箱", "密码", "创建账号"]) {
    expect(labels).toContain(label);
  }

  await act(async () => {
    const result = await agent.act({
      steps: [
        { ref: "昵称", action: "setValue", args: ["Agent 学习者"] },
        { ref: "邮箱", action: "setValue", args: ["agent@example.com"] },
        { ref: "密码", action: "setValue", args: [password] },
      ],
    });
    expect(result.ok, result.error?.message).toBe(true);
  });
  expect((screen.getByLabelText("邮箱") as HTMLInputElement).value).toBe(
    "agent@example.com"
  );
  await act(async () => {
    const result = await agent.act({
      steps: [{ ref: "创建账号", action: "press" }],
    });
    expect(result.ok, result.error?.message).toBe(true);
  });
  expect(
    await screen.findByText(/欢迎，学习者（learner@example\.com）！账号已创建并自动登录。/)
  ).toBeTruthy();
});

test("switches between dark, light, and system color schemes and persists selection", async () => {
  setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  const themeGroup = screen.getByRole("radiogroup", { name: "主题模式" });
  expect(themeGroup).toBeTruthy();

  await person.click(screen.getByRole("radio", { name: "深色" }));
  expect(document.documentElement.getAttribute("data-color-scheme")).toBe("dark");
  expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

  await person.click(screen.getByRole("radio", { name: "浅色" }));
  expect(document.documentElement.getAttribute("data-color-scheme")).toBe("light");
  expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

  await person.click(screen.getByRole("radio", { name: "跟随系统" }));
  expect(document.documentElement.getAttribute("data-color-scheme")).toBe("system");
  expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
});

test("logs in via dialog, loads token usage without exposing secrets, and logs out", async () => {
  const fetcher = setupFetch(201, success, {
    usageSummary: {
      status: 200,
      body: {
        summary: {
          request_count: 3,
          prompt_tokens: 340,
          completion_tokens: 140,
          total_tokens: 480,
          by_model: [],
        },
        request_id: "usage-req-1",
      },
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  await person.click((await screen.findAllByRole("button", { name: "登录" }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "账号登录" });
  await person.type(within(dialog).getByLabelText("邮箱"), "learner@example.com");
  await person.type(
    within(dialog).getByLabelText("密码", { exact: true }),
    password
  );
  await person.click(within(dialog).getByRole("button", { name: "登录" }));

  expect(await screen.findByText(/已登录「学习者」/)).toBeTruthy();
  expect(screen.queryByText("480 tokens · 3 次")).toBeNull();

  await enableDevMode(person);
  expect(await screen.findByText("480 tokens · 3 次")).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "查看请求链路" }));
  expect(await screen.findByText("login-req-1")).toBeTruthy();
  expect(document.body.textContent).not.toContain(password);
  expect(document.body.textContent).not.toContain("secret-jwt-token-value");

  await person.click(screen.getByRole("button", { name: "关闭调试抽屉" }));
  await person.click(screen.getByRole("button", { name: "退出" }));
  expect(await screen.findByText("已退出当前账号。")).toBeTruthy();
  expect(screen.getByText("未登录访客")).toBeTruthy();

  const logoutCall = fetcher.mock.calls.find(([url]) =>
    String(url).endsWith("/auth/logout")
  );
  expect(logoutCall?.[1]?.credentials).toBe("include");
});

test("shows 429 rate-limit alert with Retry-After in login dialog", async () => {
  setupFetch(201, success, {
    login: {
      status: 429,
      headers: { "Retry-After": "42" },
      body: {
        detail: "请求过于频繁，请稍后再试。",
        request_id: "rate-limit-req",
      },
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  await person.click((await screen.findAllByRole("button", { name: "登录" }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "账号登录" });
  await person.type(within(dialog).getByLabelText("邮箱"), "learner@example.com");
  await person.type(
    within(dialog).getByLabelText("密码", { exact: true }),
    password
  );
  await person.click(within(dialog).getByRole("button", { name: "登录" }));

  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("请求过于频繁");
  expect(alert.textContent).toContain("42 秒");
  expect(alert.textContent).toContain("rate-limit-req");
});

test("restores authenticated session and usage summary from GET /auth/me on mount", async () => {
  setupFetch(201, success, {
    me: {
      status: 200,
      body: { user: mockUser, request_id: "me-200" },
    },
    usageSummary: {
      status: 200,
      body: {
        summary: {
          request_count: 2,
          prompt_tokens: 120,
          completion_tokens: 80,
          total_tokens: 200,
          by_model: [],
        },
        request_id: "usage-200",
      },
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  expect((await screen.findAllByText("学习者")).length).toBeGreaterThan(0);
  await enableDevMode(person);
  expect(await screen.findByText("200 tokens · 2 次")).toBeTruthy();
});

test("streams SSE assistant reply for authenticated user, logs trace, and deletes conversation", async () => {
  const fetcher = setupFetch(201, success, {
    me: {
      status: 200,
      body: { user: mockUser, request_id: "me-200" },
    },
    usageSummary: {
      status: 200,
      body: {
        summary: {
          request_count: 1,
          prompt_tokens: 30,
          completion_tokens: 18,
          total_tokens: 48,
          by_model: [],
        },
        request_id: "usage-after-stream",
      },
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  expect((await screen.findAllByText("学习者")).length).toBeGreaterThan(0);
  await enableDevMode(person);
  expect(await screen.findByText("48 tokens · 1 次")).toBeTruthy();

  const composer = screen.getByLabelText("输入消息");
  await person.type(composer, "解释一下 SSE");
  await person.click(screen.getByRole("button", { name: "发送" }));

  expect(
    await screen.findByText("SSE 是基于 HTTP 的单向流式推送协议。")
  ).toBeTruthy();
  expect(screen.getByText("模拟流")).toBeTruthy();
  expect(screen.getByText("48 tokens")).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "查看请求链路" }));
  expect(await screen.findByText("stream-req-1")).toBeTruthy();
  await person.click(screen.getByRole("button", { name: "关闭调试抽屉" }));

  const deleteBtn = screen.getByRole("button", { name: "删除会话 解释一下 SSE" });
  await person.click(deleteBtn);

  await waitFor(() => {
    expect(
      fetcher.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith("/conversations/conv-server-1") &&
          init?.method === "DELETE"
      )
    ).toBe(true);
  });
  expect(await screen.findByText("你好，今天想处理什么？")).toBeTruthy();
});

test("ingests knowledge document, runs pgvector recall search, and renders RAG citations in chat", async () => {
  setupFetch(201, success, {
    me: {
      status: 200,
      body: { user: mockUser, request_id: "me-200" },
    },
    streamSse: [
      'event: meta\ndata: {"request_id":"rag-stream-1","conversation_id":"conv-server-1","conversation_title":"什么是 HNSW","model":"gpt-4o-mini","provider":"mock","rag_enabled":true,"citations":[{"chunk_id":"chunk-1","document_id":"doc-1","filename":"pgvector-guide.md","chunk_index":0,"score":0.87,"preview":"pgvector 使用 HNSW 余弦索引加速 1536 维检索。"}]}\n\n',
      'event: delta\ndata: {"content":"根据知识库 [1]，pgvector 使用 HNSW 索引加速检索。"}\n\n',
      'event: done\ndata: {"message_id":"msg-rag-1","conversation_id":"conv-server-1","conversation_title":"什么是 HNSW","model":"gpt-4o-mini","provider":"mock","usage":{"prompt_tokens":42,"completion_tokens":20,"total_tokens":62},"chunk_count":1,"duration_ms":18,"request_id":"rag-stream-1"}\n\n',
    ],
  });
  const person = userEvent.setup();
  render(<HomePage />);

  expect((await screen.findAllByText("学习者")).length).toBeGreaterThan(0);

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  const nameInput = await screen.findByLabelText("文档名称");
  await person.clear(nameInput);
  await person.type(nameInput, "pgvector-guide.md");
  await person.type(
    screen.getByLabelText("文档正文"),
    "pgvector 使用 HNSW 余弦索引加速 1536 维检索。"
  );
  await person.click(screen.getByRole("button", { name: "添加到知识库" }));

  expect(
    await screen.findByText(
      "「pgvector-guide.md」已添加到知识库，现在可以在对话中直接提问。"
    )
  ).toBeTruthy();
  expect(screen.getByText("pgvector-guide.md")).toBeTruthy();
  expect(screen.queryByLabelText("向量检索问题")).toBeNull();

  await enableDevMode(person);
  await person.type(screen.getByLabelText("向量检索问题"), "pgvector HNSW");
  await person.click(screen.getByRole("button", { name: "测试召回" }));
  expect(await screen.findByText("相似度 87%")).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "返回对话" }));
  await person.type(screen.getByLabelText("输入消息"), "什么是 HNSW");
  await person.click(screen.getByRole("button", { name: "发送" }));

  expect(
    await screen.findByText("根据知识库 [1]，pgvector 使用 HNSW 索引加速检索。")
  ).toBeTruthy();
  expect(await screen.findByText("参考来源（1）")).toBeTruthy();
  expect(
    screen.getByText(/\[1\] pgvector-guide\.md · 片段 #0（相似度 87%）/)
  ).toBeTruthy();
});

test("handles HITL interrupt in chat, approves resume, and syncs cross-thread memory", async () => {
  const fetcher = setupFetch(201, success, {
    me: {
      status: 200,
      body: { user: mockUser, request_id: "me-200" },
    },
    streamSse: [
      'event: meta\ndata: {"request_id":"hitl-stream-1","conversation_id":"conv-server-1","conversation_title":"记住：优先用 TypeScript 示例","model":"gpt-4o-mini","provider":"mock","rag_enabled":true,"citations":[],"memories":[]}\n\n',
      'event: interrupt\ndata: {"run_id":"run-1","status":"waiting_approval","tool_name":"save_user_memory","tool_args":{"category":"preference","content":"优先用 TypeScript 示例"},"reason":"写入跨会话长期记忆需人工确认","summary":"计划将以下内容写入你的长期记忆：「优先用 TypeScript 示例」","request_id":"hitl-stream-1"}\n\n',
      'event: done\ndata: {"message_id":"msg-int-1","conversation_id":"conv-server-1","conversation_title":"记住：优先用 TypeScript 示例","model":"gpt-4o-mini","provider":"mock","interrupted":true,"usage":{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0},"chunk_count":0,"duration_ms":2,"request_id":"hitl-stream-1"}\n\n',
    ],
  });
  const person = userEvent.setup();
  render(<HomePage />);

  expect((await screen.findAllByText("学习者")).length).toBeGreaterThan(0);

  await person.type(
    screen.getByLabelText("输入消息"),
    "记住：优先用 TypeScript 示例"
  );
  await person.click(screen.getByRole("button", { name: "发送" }));

  expect(await screen.findByText("确认保存这条个人记忆？")).toBeTruthy();
  expect(screen.queryByText("save_user_memory")).toBeNull();
  await person.click(screen.getByRole("button", { name: "确认保存" }));

  expect(
    await screen.findByText(
      "已批准并从断点恢复执行：这条信息已写入你的跨会话长期记忆。"
    )
  ).toBeTruthy();
  expect(screen.getByText("已保存为个人记忆")).toBeTruthy();

  expect(
    fetcher.mock.calls.some(
      ([url, init]) =>
        String(url).endsWith("/agent/runs/run-1/resume") &&
        init?.method === "POST"
    )
  ).toBe(true);

  await person.click(screen.getByRole("tab", { name: /记忆/ }));
  expect(await screen.findByText("优先用 TypeScript 示例")).toBeTruthy();
});

test("deleting the active conversation loads and shows the remaining conversation history", async () => {
  const convA = {
    id: "conv-A",
    title: "会话甲",
    model: "gpt-4o-mini",
    created_at: "2026-12-09T03:00:00Z",
    updated_at: "2026-12-09T03:00:00Z",
    message_count: 1,
  };
  const convB = {
    id: "conv-B",
    title: "会话乙",
    model: "gpt-4o-mini",
    created_at: "2026-12-09T03:00:00Z",
    updated_at: "2026-12-09T03:00:00Z",
    message_count: 1,
  };
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });

  const fetcher = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const target = String(url);
    const method = (init?.method ?? "GET").toUpperCase();
    if (target.endsWith("/auth/me")) {
      return json({ user: mockUser, request_id: "me-200" });
    }
    if (target.endsWith("/usage/summary")) {
      return json(emptyUsage);
    }
    if (target.endsWith("/conversations") && method === "GET") {
      return json({ conversations: [convA, convB], request_id: "convs" });
    }
    if (target.endsWith("/conversations/conv-A/messages") && method === "GET") {
      return json({
        conversation: convA,
        messages: [
          { id: "m-A", role: "assistant", content: "甲会话的历史回复", created_at: "2026-12-09T03:00:01Z" },
        ],
        request_id: "msgs-A",
      });
    }
    if (target.endsWith("/conversations/conv-B/messages") && method === "GET") {
      return json({
        conversation: convB,
        messages: [
          { id: "m-B", role: "assistant", content: "乙会话的历史回复", created_at: "2026-12-09T03:00:02Z" },
        ],
        request_id: "msgs-B",
      });
    }
    if (target.endsWith("/conversations/conv-A") && method === "DELETE") {
      return json({ ok: true, conversation_id: "conv-A", request_id: "del-A" });
    }
    if (target.endsWith("/documents")) {
      return json({ documents: [], request_id: "docs" });
    }
    if (target.endsWith("/memories")) {
      return json({ memories: [], request_id: "mems" });
    }
    return json({ status: "ok", checks: { postgres: "ok", redis: "ok" } });
  });
  vi.stubGlobal("fetch", fetcher);

  const person = userEvent.setup();
  render(<HomePage />);

  expect(await screen.findByText("甲会话的历史回复")).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "删除会话 会话甲" }));

  expect(await screen.findByText("乙会话的历史回复")).toBeTruthy();
  expect(screen.queryByText("你好，今天想处理什么？")).toBeNull();
  expect(
    fetcher.mock.calls.some(
      ([url, init]) =>
        String(url).endsWith("/conversations/conv-B/messages") &&
        (init?.method ?? "GET").toUpperCase() === "GET"
    )
  ).toBe(true);
});

test("switching accounts clears the previous user's knowledge draft", async () => {
  const userB = {
    id: "user-b-id",
    email: "b@example.com",
    display_name: "乙用户",
    is_active: true,
    created_at: "2026-12-09T03:00:00Z",
  };
  setupFetch(201, success, {
    me: { status: 200, body: { user: mockUser, request_id: "me-A" } },
    login: {
      status: 200,
      body: {
        user: userB,
        access_token: "token-for-b",
        token_type: "bearer",
        expires_in: 3600,
        request_id: "login-B",
      },
    },
  });
  const person = userEvent.setup();
  render(<HomePage />);

  expect((await screen.findAllByText("学习者")).length).toBeGreaterThan(0);

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  const draftA = await screen.findByLabelText("文档正文");
  await person.type(draftA, "A_PRIVATE_DRAFT");
  expect((screen.getByLabelText("文档正文") as HTMLTextAreaElement).value).toBe(
    "A_PRIVATE_DRAFT"
  );

  await person.click(screen.getByRole("button", { name: "退出" }));
  await screen.findByText("未登录访客");

  await person.click(screen.getAllByRole("button", { name: "登录" })[0]);
  const dialog = await screen.findByRole("dialog", { name: "账号登录" });
  await person.type(within(dialog).getByLabelText("邮箱"), "b@example.com");
  await person.type(
    within(dialog).getByLabelText("密码", { exact: true }),
    password
  );
  await person.click(within(dialog).getByRole("button", { name: "登录" }));

  expect(await screen.findByText(/已登录「乙用户」/)).toBeTruthy();

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  const draftB = await screen.findByLabelText("文档正文");
  expect((draftB as HTMLTextAreaElement).value).toBe("");
  expect(screen.queryByDisplayValue("A_PRIVATE_DRAFT")).toBeNull();
});

test("shows loading skeletons during initial session restore and settles into empty workspace", async () => {
  let resolveAuth!: (res: Response) => void;
  const authPromise = new Promise<Response>((resolve) => {
    resolveAuth = resolve;
  });
  const fetcher = vi.fn(async (url: string | URL | Request) => {
    if (String(url).endsWith("/auth/me")) {
      return authPromise;
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } }),
      { status: 200 }
    );
  });
  vi.stubGlobal("fetch", fetcher);

  render(<HomePage />);

  expect(screen.getByRole("status", { name: "正在恢复登录状态" })).toBeTruthy();
  expect(screen.getByRole("status", { name: "正在加载会话列表" })).toBeTruthy();
  expect(screen.getByRole("status", { name: "正在加载对话内容" })).toBeTruthy();
  expect(screen.queryByText("未登录访客")).toBeNull();

  resolveAuth(
    new Response(JSON.stringify({ detail: "未登录" }), { status: 401 })
  );

  expect(await screen.findByText("未登录访客")).toBeTruthy();
  expect(await screen.findByText("你好，今天想处理什么？")).toBeTruthy();
  expect(screen.queryByRole("status", { name: "正在加载对话内容" })).toBeNull();
});

test("hides developer mode toggle in production when NEXT_PUBLIC_ENABLE_DEV_MODE is not enabled", async () => {
  vi.stubEnv("NODE_ENV", "production");
  setupFetch();
  render(<HomePage />);

  expect(await screen.findByText("未登录访客")).toBeTruthy();
  expect(screen.queryByLabelText("开发者模式")).toBeNull();
  expect(screen.queryByRole("button", { name: /链路调试/ })).toBeNull();
});

test("renders invite code field and submits invite_code when backend requires invite registration", async () => {
  const fetcher = vi.fn(async (url: string | URL | Request, _init?: RequestInit) => {
    const target = String(url);
    if (target.endsWith("/auth/config")) {
      return new Response(JSON.stringify({ invite_code_required: true }), {
        status: 200,
      });
    }
    if (target.endsWith("/auth/me")) {
      return new Response(JSON.stringify({ detail: "未登录" }), {
        status: 401,
      });
    }
    if (target.endsWith("/users")) {
      return new Response(JSON.stringify(success), { status: 201 });
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } }),
      { status: 200 }
    );
  });
  vi.stubGlobal("fetch", fetcher);

  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await fillRegisterForm(person);
  const inviteInput = await screen.findByLabelText("邀请码");
  await person.type(inviteInput, "demo-2026");
  await person.click(screen.getByRole("button", { name: "创建账号" }));

  expect(
    await screen.findByText(/欢迎，学习者（learner@example\.com）！账号已创建并自动登录。/)
  ).toBeTruthy();

  const request = fetcher.mock.calls.find(([url]) =>
    String(url).endsWith("/users")
  );
  expect(JSON.parse(String(request?.[1]?.body))).toEqual({
    email: "learner@example.com",
    display_name: "学习者",
    password,
    role: "employee",
    invite_code: "demo-2026",
  });
});

test("shows cloud-demo degradation notice when backend disables async PDF/image upload", async () => {
  const fetcher = vi.fn(async (url: string | URL | Request) => {
    const target = String(url);
    if (target.endsWith("/auth/config")) {
      return new Response(
        JSON.stringify({
          invite_code_required: false,
          document_async_upload_enabled: false,
        }),
        { status: 200 }
      );
    }
    if (target.endsWith("/auth/me")) {
      return new Response(JSON.stringify({ user: mockUser }), { status: 200 });
    }
    if (target.endsWith("/documents")) {
      return new Response(JSON.stringify({ documents: [] }), { status: 200 });
    }
    if (target.endsWith("/conversations")) {
      return new Response(JSON.stringify({ conversations: [] }), { status: 200 });
    }
    if (target.endsWith("/memories")) {
      return new Response(JSON.stringify({ memories: [] }), { status: 200 });
    }
    if (target.endsWith("/usage/summary")) {
      return new Response(
        JSON.stringify({
          summary: {
            request_count: 0,
            prompt_tokens: 0,
            completion_tokens: 0,
            total_tokens: 0,
            by_model: [],
          },
        }),
        { status: 200 }
      );
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } }),
      { status: 200 }
    );
  });
  vi.stubGlobal("fetch", fetcher);

  const person = userEvent.setup();
  render(<HomePage />);

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  expect(
    await screen.findByText(/当前云端演示版支持 Markdown\/TXT/)
  ).toBeTruthy();

  const fileInput = document.querySelector('input[type="file"]');
  expect(fileInput?.getAttribute("accept")).not.toContain(".pdf");
});

test("seeds enterprise IT/HR sample documents and enforces role-separated ticket approval", async () => {
  const approverUser = {
    ...mockUser,
    id: "user-approver-1",
    email: "approver@example.com",
    display_name: "李主管",
    role: "approver",
  };
  const employeeTicket = {
    id: "ticket-1",
    ticket_no: "TK-20261218-AB12",
    category: "it_support",
    priority: "high",
    title: "开通公司内网 VPN 权限",
    description: "居家办公需要访问 GitLab 与测试环境。",
    status: "pending_approval",
    requester_id: "user-employee-1",
    requester_name: "张三",
    agent_run_id: "run-1",
    timeline: [
      {
        action: "submitted",
        actor_name: "张三",
        actor_role: "employee",
        at: "2026-12-18T02:00:00Z",
        note: "提交工单",
      },
    ],
    created_at: "2026-12-18T02:00:00Z",
    updated_at: "2026-12-18T02:00:00Z",
  };
  let currentTicket = { ...employeeTicket };
  const fetcher = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const target = String(url);
    const method = (init?.method ?? "GET").toUpperCase();
    if (target.endsWith("/auth/config")) {
      return new Response(
        JSON.stringify({
          invite_code_required: false,
          document_async_upload_enabled: false,
        }),
        { status: 200 }
      );
    }
    if (target.endsWith("/auth/me")) {
      return new Response(JSON.stringify({ user: approverUser }), { status: 200 });
    }
    if (target.endsWith("/documents/seed-samples") && method === "POST") {
      return new Response(
        JSON.stringify({
          created_count: 2,
          skipped_count: 0,
          documents: [
            {
              id: "doc-sample-1",
              filename: "企业IT服务与账号权限管理规范.md",
              content_type: "text/markdown",
              file_size: 512,
              status: "ready",
              chunk_count: 2,
              created_at: "2026-12-18T02:00:00Z",
              updated_at: "2026-12-18T02:00:00Z",
            },
          ],
        }),
        { status: 201 }
      );
    }
    if (target.endsWith("/documents")) {
      return new Response(JSON.stringify({ documents: [] }), { status: 200 });
    }
    if (target.includes("/tickets") && method === "GET") {
      const urlObj = new URL(target);
      const reqPage = Number(urlObj.searchParams.get("page") ?? "1");
      const reqPageSize = Number(urlObj.searchParams.get("page_size") ?? "10");
      return new Response(
        JSON.stringify({
          tickets: [currentTicket],
          page: reqPage,
          page_size: reqPageSize,
          total: 15,
          total_pages: 2,
          status_counts: {
            all: 15,
            pending_approval: currentTicket.status === "pending_approval" ? 1 : 0,
            open: currentTicket.status === "open" ? 1 : 0,
            in_progress: 0,
            resolved: currentTicket.status === "resolved" ? 1 : 0,
            rejected: 0,
            cancelled: 0,
          },
          pending_approval_count: currentTicket.status === "pending_approval" ? 1 : 0,
        }),
        { status: 200 }
      );
    }
    if (target.endsWith("/tickets/ticket-1/review") && method === "POST") {
      currentTicket = {
        ...currentTicket,
        status: "open",
        approver_id: approverUser.id,
        approver_name: "李主管",
        approval_comment: "审批通过",
      };
      return new Response(JSON.stringify({ ticket: currentTicket }), {
        status: 200,
      });
    }
    if (target.endsWith("/tickets/ticket-1") && method === "PATCH") {
      currentTicket = {
        ...currentTicket,
        status: "resolved",
        assignee_id: approverUser.id,
        assignee_name: "李主管",
      };
      return new Response(JSON.stringify({ ticket: currentTicket }), {
        status: 200,
      });
    }
    if (target.endsWith("/conversations")) {
      return new Response(JSON.stringify({ conversations: [] }), { status: 200 });
    }
    if (target.endsWith("/memories")) {
      return new Response(JSON.stringify({ memories: [] }), { status: 200 });
    }
    if (target.endsWith("/usage/summary")) {
      return new Response(
        JSON.stringify({
          summary: {
            request_count: 0,
            prompt_tokens: 0,
            completion_tokens: 0,
            total_tokens: 0,
            by_model: [],
          },
        }),
        { status: 200 }
      );
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } }),
      { status: 200 }
    );
  });
  vi.stubGlobal("fetch", fetcher);

  const person = userEvent.setup();
  render(<HomePage />);

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  await person.click(
    await screen.findByRole("button", { name: "一键导入企业 IT/HR 制度样板" })
  );
  expect(await screen.findByText(/已导入 2 份企业 IT\/HR 制度样板文档/)).toBeTruthy();

  await person.click(screen.getByRole("tab", { name: /工单/ }));
  expect((await screen.findAllByText("TK-20261218-AB12")).length).toBeGreaterThan(0);
  expect(screen.getAllByText("开通公司内网 VPN 权限").length).toBeGreaterThan(0);

  await person.click(screen.getByRole("button", { name: "同意通过" }));
  expect(await screen.findByText(/状态：待受理/)).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "标记已解决" }));
  expect(await screen.findByText(/状态：已解决/)).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "下一页" }));
  expect(await screen.findByText(/第 2\/2 页/)).toBeTruthy();
  const page2Calls = fetcher.mock.calls.filter(([url]) =>
    String(url).includes("/tickets") && String(url).includes("page=2")
  );
  expect(page2Calls.length).toBeGreaterThan(0);
});

test("supports cockpit live workbench dock toggle, sidebar collapse, and command palette", async () => {
  const fetcher = vi.fn(async (url: string | URL | Request) => {
    const target = String(url);
    if (target.endsWith("/auth/config")) {
      return new Response(
        JSON.stringify({
          invite_code_required: false,
          document_async_upload_enabled: false,
        }),
        { status: 200 }
      );
    }
    if (target.endsWith("/auth/me")) {
      return new Response(JSON.stringify({ detail: "unauthenticated" }), {
        status: 401,
      });
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } }),
      { status: 200 }
    );
  });
  vi.stubGlobal("fetch", fetcher);

  const person = userEvent.setup();
  render(<HomePage />);

  expect(await screen.findByText("Live Workbench")).toBeTruthy();

  // Toggle right live workbench dock off and on
  await person.click(screen.getByRole("button", { name: "收起伴随工作台" }));
  expect(screen.queryByText("Live Workbench")).toBeNull();
  await person.click(screen.getByRole("button", { name: "工作台" }));
  expect(await screen.findByText("Live Workbench")).toBeTruthy();

  // Collapse and expand session sidebar from activity rail
  await person.click(screen.getByRole("button", { name: "折叠会话侧栏" }));
  expect(screen.queryByText("最近会话")).toBeNull();
  await person.click(screen.getByRole("button", { name: "展开会话侧栏" }));
  expect(await screen.findByText("最近会话")).toBeTruthy();

  // Open command palette and jump to knowledge tab
  await person.click(screen.getByRole("button", { name: "打开全局命令面板" }));
  expect(await screen.findByLabelText("搜索命令")).toBeTruthy();
  await person.click(screen.getByRole("option", { name: /打开知识库/ }));
  expect(
    screen.getByRole("tab", { name: "知识库" }).getAttribute("aria-selected")
  ).toBe("true");
});
