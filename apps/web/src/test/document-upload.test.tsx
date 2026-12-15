import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import HomePage from "@/app/page";

const user = { id: "parser-user", email: "parser@example.com", display_name: "文档用户", is_active: true, created_at: "2026-12-14T00:00:00Z" };
const doc = { id: "doc-scan", filename: "scan.pdf", content_type: "application/pdf", file_size: 100,
  status: "pending", chunk_count: 0, created_at: "2026-12-14T00:00:00Z", updated_at: "2026-12-14T00:00:00Z" };

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function mockApi(initialDocuments: unknown[] = []) {
  let documents = initialDocuments;
  const fetcher = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const target = String(url);
    let body: unknown = {};
    let status = 200;
    if (target.endsWith("/auth/me")) body = { user };
    else if (target.endsWith("/health/ready")) body = { status: "ok", checks: { postgres: "ok", redis: "ok" } };
    else if (target.endsWith("/conversations")) body = { conversations: [] };
    else if (target.endsWith("/memories")) body = { memories: [] };
    else if (target.endsWith("/documents/upload")) {
      status = 202; body = { document: doc }; documents = [{ ...doc, status: "ready", chunk_count: 3 }];
    } else if (target.endsWith("/retry")) {
      status = 202; body = { document: doc }; documents = [{ ...doc, status: "ready", chunk_count: 3 }];
    } else if (target.endsWith("/documents")) body = { documents };
    return new Response(JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

test("uploads a PDF as binary FormData, polls to ready, and links the original", async () => {
  const fetcher = mockApi();
  const person = userEvent.setup();
  const { container } = render(<HomePage />);
  await screen.findAllByText("文档用户");
  await person.click(screen.getByRole("tab", { name: "知识库" }));
  const file = new File(["%PDF-1.4"], "scan.pdf", { type: "application/pdf" });
  await person.upload(container.querySelector('input[type="file"]')!, file);
  expect(await screen.findByText(/等待处理/)).toBeTruthy();
  const call = fetcher.mock.calls.find(([url]) => String(url).endsWith("/documents/upload"));
  expect(call?.[1]?.body).toBeInstanceOf(FormData);
  expect((call?.[1]?.body as FormData).get("file")).toBe(file);
  expect(call?.[1]?.headers).toBeUndefined();
  await waitFor(() => expect(screen.getByText(/已就绪/)).toBeTruthy(), { timeout: 5000 });
  expect(screen.getByRole("link", { name: "查看原文" }).getAttribute("href")).toContain("/documents/doc-scan/source");
});

test("shows parsing failures and allows retry", async () => {
  const fetcher = mockApi([{ ...doc, status: "failed", error_message: "文件无法解析" }]);
  const person = userEvent.setup();
  render(<HomePage />);
  await screen.findAllByText("文档用户");
  await person.click(screen.getByRole("tab", { name: "知识库" }));
  expect(await screen.findByText("文件无法解析")).toBeTruthy();
  await person.click(screen.getByRole("button", { name: "重试" }));
  expect(await screen.findByText(/等待处理/)).toBeTruthy();
  expect(fetcher.mock.calls.some(([url, init]) => String(url).endsWith("/doc-scan/retry") && init?.method === "POST")).toBe(true);
});

test("rejects oversized files before uploading", async () => {
  const fetcher = mockApi();
  const person = userEvent.setup();
  const { container } = render(<HomePage />);
  await screen.findAllByText("文档用户");
  await person.click(screen.getByRole("tab", { name: "知识库" }));
  const file = new File(["%PDF-"], "big.pdf", { type: "application/pdf" });
  Object.defineProperty(file, "size", { value: 21 * 1024 * 1024 });
  await person.upload(container.querySelector('input[type="file"]')!, file);
  expect(await screen.findByText("文件过大，最大支持 20 MB。")).toBeTruthy();
  expect(fetcher.mock.calls.some(([url]) => String(url).endsWith("/documents/upload"))).toBe(false);
});
