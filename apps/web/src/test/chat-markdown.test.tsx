import { render, screen, within } from "@testing-library/react";
import { Tabs } from "@ui-sdk/react/tabs";
import { expect, test } from "vitest";
import { ChatPanel } from "@/components/workspace/chat-panel";
import type { ChatMessage } from "@/lib/types";

const noop = () => {};

function chat(content: string, role: ChatMessage["role"] = "assistant", streaming = false) {
  return (
    <Tabs defaultValue="chat">
      <ChatPanel
        conversation={{ id: "markdown", title: "Markdown", model: "test", updatedAt: "", messages: [
          { id: "reply", role, content, createdAt: "", streaming },
        ] }}
        currentUser={null} ragEnabled={false} devMode={false} draft=""
        isStreaming={streaming} resumingRunId={null}
        onRagChange={noop} onDraftChange={noop} onSendMessage={noop}
        onStopStreaming={noop} onResumeAgentRun={noop}
        onOpenLogin={noop} onOpenRegister={noop} onOpenInspectorForLog={noop}
      />
    </Tabs>
  );
}

test("assistant replies render Markdown structure and GFM tables", () => {
  const { container } = render(chat([
    "## 报销规则", "", "**结论：** 按额度报销。", "", "- 北京：140 元 [1]", "- 其他城市：110 元 [2]", "",
    "> 请保留记录。", "", "执行 `print(1)`：", "", "```python", "print(1)", "```", "",
    "| 城市 | 额度 |", "| --- | --- |", "| 北京 | 140 元 |", "", "[查看说明](https://example.com/policy)",
  ].join("\n")));
  expect(screen.getByRole("heading", { name: "报销规则", level: 2 })).toBeTruthy();
  expect(container.querySelector("strong")?.textContent).toBe("结论：");
  expect(screen.getByText("北京：140 元 [1]").closest("li")).toBeTruthy();
  expect(container.querySelector("blockquote")?.textContent).toContain("请保留记录");
  expect(container.querySelector("pre code")?.textContent).toBe("print(1)\n");
  expect(within(screen.getByRole("table")).getByRole("cell", { name: "140 元" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "查看说明" }).getAttribute("href")).toBe("https://example.com/policy");
});

test("user messages keep their literal text", () => {
  const { container } = render(chat("**不要转换**\n- 原始输入", "user"));
  expect(screen.getByText(/\*\*不要转换\*\*/)).toBeTruthy();
  expect(container.querySelector("strong")).toBeNull();
});

test("streaming replies render incomplete Markdown and update when completed", () => {
  const { container, rerender } = render(chat("", "assistant", true));
  expect(screen.getByText("正在思考并生成回复…")).toBeTruthy();
  rerender(chat("**结论", "assistant", true));
  expect(screen.getByText("**结论")).toBeTruthy();
  rerender(chat("**结论**\n\n```python\nprint(1)", "assistant", true));
  expect(container.querySelector("strong")?.textContent).toBe("结论");
  expect(container.querySelector("pre code")?.textContent).toContain("print(1)");
  rerender(chat("**结论**\n\n```python\nprint(1)\n```"));
  expect(screen.queryByText("生成中…")).toBeNull();
  expect(container.querySelector("pre code")?.textContent).toBe("print(1)\n");
});

test("assistant content cannot inject HTML or script links", () => {
  const { container } = render(chat('<script>alert(1)</script>\n\n<img src="x" onerror="alert(1)">\n\n[危险链接](javascript:alert%281%29)\n\n[安全链接](https://example.com)'));
  expect(container.querySelector("script, img, iframe, [onerror]")).toBeNull();
  expect(screen.getByText("危险链接").getAttribute("href") ?? "").toBe("");
  expect(screen.getByRole("link", { name: "安全链接" }).getAttribute("href")).toBe("https://example.com");
});
