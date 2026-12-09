import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createAgent } from "@ui-sdk/react/agent";
import { afterEach, expect, test, vi } from "vitest";
import HomePage from "./page";
import { THEME_STORAGE_KEY, colorScheme } from "./theme";

const agent = createAgent();
const password = "Lesson-password-42!";
const success = {
  user: {
    id: "7b0e5e87-a75d-4282-ac60-1b4b6ceb452c",
    email: "learner@example.com",
    display_name: "学习者",
    is_active: true,
    created_at: "2026-12-09T03:00:00Z",
  },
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

function setupFetch(status = 201, body: unknown = success) {
  const fetcher = vi.fn(async (url: string | URL | Request, _init?: RequestInit) => {
    if (String(url).endsWith("/users")) {
      return new Response(JSON.stringify(body), { status });
    }
    return new Response(
      JSON.stringify({ status: "ok", checks: { postgres: "ok", redis: "ok" } })
    );
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

async function openRegisterDialog(person: ReturnType<typeof userEvent.setup>) {
  await person.click(screen.getAllByRole("button", { name: "注册账号" })[0]);
  await screen.findByLabelText("昵称");
}

async function fillRegisterForm(person: ReturnType<typeof userEvent.setup>) {
  await person.type(screen.getByLabelText("昵称"), "学习者");
  await person.type(screen.getByLabelText("邮箱"), "learner@example.com");
  await person.type(screen.getByLabelText("密码", { exact: true }), password);
}

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(document, "modelContext");
  colorScheme.set("system");
  localStorage.clear();
  document.documentElement.removeAttribute("data-color-scheme");
});

test("renders AI workspace shell instead of learning lab copy", async () => {
  setupFetch();
  render(<HomePage />);

  expect(screen.getByLabelText("输入消息")).toBeTruthy();
  expect(screen.getByRole("button", { name: "新建对话" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "对话" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "知识库" })).toBeTruthy();
  expect(document.body.textContent).not.toContain("学习实验室");
  expect(document.body.textContent).not.toContain("从一次注册，看见完整链路");
  expect(await screen.findByText("服务就绪")).toBeTruthy();
});

test("registers via dialog, logs event into chat, and inspects trace in drawer without exposing password", async () => {
  const fetcher = setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  await openRegisterDialog(person);
  await fillRegisterForm(person);
  await person.click(screen.getByRole("button", { name: "创建账号" }));

  expect(
    await screen.findByText(/账号「学习者」\(learner@example\.com\) 已创建并写入 PostgreSQL/)
  ).toBeTruthy();

  const request = fetcher.mock.calls.find(([url]) =>
    String(url).endsWith("/users")
  );
  expect(request?.[1]?.method).toBe("POST");
  expect(JSON.parse(String(request?.[1]?.body))).toEqual({
    email: "learner@example.com",
    display_name: "学习者",
    password,
  });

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
  expect(screen.queryByText(/已创建并写入 PostgreSQL/)).toBeNull();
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

test("supports chat submission, creating new conversation, and switching to knowledge tab", async () => {
  setupFetch();
  const person = userEvent.setup();
  render(<HomePage />);

  const composer = screen.getByLabelText("输入消息");
  await person.type(composer, "帮我解释一下 pgvector HNSW 索引");
  await person.click(screen.getByRole("button", { name: "发送" }));

  expect(
    await screen.findByText(/Day 2 数据底座阶段.*\/chat\/stream/)
  ).toBeTruthy();

  await person.click(screen.getByRole("button", { name: "新建对话" }));
  expect(await screen.findByText("你好，今天想处理什么？")).toBeTruthy();

  await person.click(screen.getByRole("tab", { name: "知识库" }));
  expect(await screen.findByText("知识库文档")).toBeTruthy();
  expect(screen.getByText("文档索引已就绪")).toBeTruthy();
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
    await screen.findByText(/账号「学习者」\(learner@example\.com\) 已创建并写入 PostgreSQL/)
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
