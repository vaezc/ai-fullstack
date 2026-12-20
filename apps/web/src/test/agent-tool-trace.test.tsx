import { render, screen } from "@testing-library/react";
import { Tabs } from "@ui-sdk/react/tabs";
import { describe, expect, test, vi } from "vitest";
import { ChatPanel } from "@/components/workspace/chat-panel";
import type { Conversation } from "@/lib/types";

describe("ChatPanel Agent Tool Trace & Context Budget", () => {
  test("renders collapsible ReAct tool steps and Dev Mode context budget pill", () => {
    const conversation: Conversation = {
      id: "conv-1",
      title: "工单进度查询",
      model: "deepseek-flash",
      updatedAt: "2026-12-20T02:00:00Z",
      persisted: true,
      messagesLoaded: true,
      messages: [
        {
          id: "m-user",
          role: "user",
          content: "查一下我之前提的 VPN 工单状态",
          createdAt: "2026-12-20T02:00:00Z",
        },
        {
          id: "m-assistant",
          role: "assistant",
          content: "你有一条待受理的 VPN 工单 `TK-20261220-AB12`。",
          createdAt: "2026-12-20T02:00:01Z",
          model: "deepseek-flash",
          provider: "openai-compatible",
          ragEnabled: true,
          contextBudget: {
            max_tokens: 6000,
            used_tokens: 412,
            system_tokens: 40,
            memory_tokens: 32,
            rag_tokens: 210,
            history_tokens: 130,
            dropped_memory_count: 0,
            dropped_rag_count: 0,
            dropped_history_count: 0,
            utilization_pct: 6.9,
          },
          toolSteps: [
            {
              step: 1,
              tool_call_id: "call_1",
              tool_name: "list_my_tickets",
              status: "completed",
              duration_ms: 4.5,
              summary: "查到 1 条历史工单（最新：TK-20261220-AB12）",
            },
          ],
        },
      ],
    };

    render(
      <Tabs value="chat">
        <ChatPanel
          conversation={conversation}
          currentUser={{
            id: "u-1",
            email: "demo@example.com",
            display_name: "周畅",
            is_active: true,
            created_at: "2026-12-20T00:00:00Z",
          }}
          ragEnabled={true}
          devMode={true}
          draft=""
          isStreaming={false}
          resumingRunId={null}
          onRagChange={vi.fn()}
          onDraftChange={vi.fn()}
          onSendMessage={vi.fn()}
          onStopStreaming={vi.fn()}
          onResumeAgentRun={vi.fn()}
          onOpenLogin={vi.fn()}
          onOpenRegister={vi.fn()}
          onOpenInspectorForLog={vi.fn()}
        />
      </Tabs>
    );

    expect(screen.getByText("已自动执行 1 步工具查询")).toBeTruthy();
    expect(screen.getByText("list_my_tickets")).toBeTruthy();
    expect(screen.getByText("4.5 ms")).toBeTruthy();
    expect(screen.getByText("上下文 412/6000 tok")).toBeTruthy();
  });
});
