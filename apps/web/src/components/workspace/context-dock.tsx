"use client";

import { useMemo, useState } from "react";
import { Button } from "@ui-sdk/react/button";
import {
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import type {
  ChatMessage,
  PublicUser,
  ServiceTicket,
  ViewMode,
} from "@/lib/types";

type ContextDockProps = {
  open: boolean;
  currentUser: PublicUser | null;
  messages: ChatMessage[];
  tickets: ServiceTicket[];
  pendingApprovalCount: number;
  ragEnabled: boolean;
  isStreaming: boolean;
  devMode: boolean;
  onClose: () => void;
  onNavigateView: (view: ViewMode) => void;
  onQuickPrompt: (prompt: string) => void;
};

type DockTab = "context" | "tickets" | "activity";

const STATUS_LABELS: Record<string, string> = {
  pending_approval: "待审批",
  open: "待受理",
  in_progress: "处理中",
  resolved: "已解决",
  rejected: "已驳回",
  cancelled: "已取消",
};

function getToolDisplayName(toolName: string, devMode: boolean): string {
  if (devMode) return toolName;
  if (toolName === "search_knowledge_base") return "检索企业知识库";
  if (toolName === "list_my_tickets") return "查询历史工单";
  if (toolName === "list_my_memories") return "读取长期记忆";
  if (toolName === "create_service_ticket") return "草拟服务工单";
  if (toolName === "save_user_memory") return "整理个人记忆";
  if (toolName === "save_knowledge_note") return "整理知识笔记";
  return toolName;
}

export function ContextDock({
  open,
  currentUser,
  messages,
  tickets,
  pendingApprovalCount,
  ragEnabled,
  isStreaming,
  devMode,
  onClose,
  onNavigateView,
  onQuickPrompt,
}: ContextDockProps) {
  const [activeTab, setActiveTab] = useState<DockTab>("context");

  const latestAssistant = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === "assistant") {
        return messages[i];
      }
    }
    return null;
  }, [messages]);

  const citations = latestAssistant?.citations ?? [];
  const memories = latestAssistant?.memories ?? [];
  const toolSteps = latestAssistant?.toolSteps ?? [];
  const contextBudget = latestAssistant?.contextBudget ?? null;

  const isApprover =
    currentUser?.role === "approver" || currentUser?.role === "admin";

  const activeTickets = useMemo(() => {
    return tickets
      .filter(
        (t) =>
          t.status === "pending_approval" ||
          t.status === "open" ||
          t.status === "in_progress"
      )
      .slice(0, 6);
  }, [tickets]);

  if (!open) return null;

  const budgetPct = contextBudget
    ? Math.min(100, Math.max(0, Math.round(contextBudget.utilization_pct)))
    : 0;

  return (
    <aside className="context-dock" aria-label="实时伴随工作台">
      <div className="context-dock-header">
        <div className="context-dock-title">
          <span
            className={`dock-pulse-dot ${isStreaming ? "is-live" : ""}`}
            aria-hidden="true"
          />
          <strong>Live Workbench</strong>
        </div>
        <button
          type="button"
          className="dock-close-btn"
          aria-label="收起伴随工作台"
          title="收起右侧面板"
          onClick={onClose}
        >
          ✕
        </button>
      </div>

      <div className="dock-tabs" role="tablist" aria-label="伴随工作台视图">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "context"}
          className={`dock-tab ${activeTab === "context" ? "is-active" : ""}`}
          onClick={() => setActiveTab("context")}
        >
          上下文
          {citations.length + memories.length > 0 && (
            <span className="dock-tab-count">
              {citations.length + memories.length}
            </span>
          )}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "tickets"}
          className={`dock-tab ${activeTab === "tickets" ? "is-active" : ""}`}
          onClick={() => setActiveTab("tickets")}
        >
          工单
          {(isApprover ? pendingApprovalCount : activeTickets.length) > 0 && (
            <span className="dock-tab-count is-accent">
              {isApprover ? pendingApprovalCount : activeTickets.length}
            </span>
          )}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "activity"}
          className={`dock-tab ${activeTab === "activity" ? "is-active" : ""}`}
          onClick={() => setActiveTab("activity")}
        >
          执行
          {toolSteps.length > 0 && (
            <span className="dock-tab-count">{toolSteps.length}</span>
          )}
        </button>
      </div>

      <ScrollArea className="dock-scroll">
        <ScrollAreaViewport className="dock-viewport">
          <ScrollAreaContent className="dock-body">
            {activeTab === "context" && (
              <div className="dock-stack">
                <section className="dock-card">
                  <div className="dock-card-head">
                    <span>会话状态</span>
                    <span
                      className={`dock-pill ${ragEnabled ? "is-ok" : ""}`}
                    >
                      {ragEnabled ? "知识检索已开启" : "纯对话模式"}
                    </span>
                  </div>
                  {contextBudget ? (
                    <div className="dock-budget">
                      <div className="dock-budget-meta">
                        <span>上下文水位</span>
                        <strong>{budgetPct}%</strong>
                      </div>
                      <div className="dock-budget-track" aria-hidden="true">
                        <span
                          className={`dock-budget-fill ${
                            budgetPct >= 80 ? "is-warn" : ""
                          }`}
                          style={{ width: `${budgetPct}%` }}
                        />
                      </div>
                      {devMode && (
                        <span className="dock-budget-detail">
                          {contextBudget.used_tokens} / {contextBudget.max_tokens} tokens
                        </span>
                      )}
                    </div>
                  ) : (
                    <p className="dock-muted">
                      发送消息后，这里会实时同步本轮引用的知识切片、召回记忆与上下文容量。
                    </p>
                  )}
                </section>

                <section className="dock-card">
                  <div className="dock-card-head">
                    <span>引用知识（{citations.length}）</span>
                    <button
                      type="button"
                      className="dock-link-btn"
                      onClick={() => onNavigateView("knowledge")}
                    >
                      管理知识库
                    </button>
                  </div>
                  {citations.length === 0 ? (
                    <p className="dock-muted">
                      当前轮次暂无知识库引用。提问公司制度或上传文档后将自动展示出处。
                    </p>
                  ) : (
                    <ul className="dock-item-list">
                      {citations.map((item) => (
                        <li key={item.chunk_id} className="dock-item">
                          <div className="dock-item-top">
                            <strong>{item.filename}</strong>
                            <span className="dock-chip">
                              {item.page_number
                                ? `P.${item.page_number}`
                                : `#${item.chunk_index + 1}`}
                            </span>
                          </div>
                          <p className="dock-item-preview">{item.preview}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>

                <section className="dock-card">
                  <div className="dock-card-head">
                    <span>召回记忆（{memories.length}）</span>
                    <button
                      type="button"
                      className="dock-link-btn"
                      onClick={() => onNavigateView("memory")}
                    >
                      管理记忆
                    </button>
                  </div>
                  {memories.length === 0 ? (
                    <p className="dock-muted">
                      跨会话偏好或背景被召回时会实时显示在这里。
                    </p>
                  ) : (
                    <ul className="dock-item-list">
                      {memories.map((mem) => (
                        <li key={mem.id} className="dock-item">
                          <p className="dock-item-preview">{mem.content}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            )}

            {activeTab === "tickets" && (
              <div className="dock-stack">
                <section className="dock-card">
                  <div className="dock-card-head">
                    <span>
                      {isApprover ? "待办与流转工单" : "我的进行中工单"}
                    </span>
                    <button
                      type="button"
                      className="dock-link-btn"
                      onClick={() => onNavigateView("tickets")}
                    >
                      打开台账
                    </button>
                  </div>
                  {!currentUser ? (
                    <p className="dock-muted">
                      登录后可在此实时追踪待审批与处理中的服务工单。
                    </p>
                  ) : activeTickets.length === 0 ? (
                    <div className="dock-empty-action">
                      <p className="dock-muted">
                        当前没有待审批或进行中的工单。
                      </p>
                      <Button
                        className="secondary-sm-btn"
                        onClick={() =>
                          onQuickPrompt(
                            "帮我提一个 IT 工单：需要开通远程办公 VPN 权限，并说明审批流程。"
                          )
                        }
                      >
                        让 AI 草拟一张工单
                      </Button>
                    </div>
                  ) : (
                    <ul className="dock-item-list">
                      {activeTickets.map((ticket) => (
                        <li key={ticket.id} className="dock-item">
                          <button
                            type="button"
                            className="dock-ticket-btn"
                            onClick={() => onNavigateView("tickets")}
                          >
                            <div className="dock-item-top">
                              <span className="dock-chip">
                                {ticket.ticket_no}
                              </span>
                              <span
                                className={`ticket-status-pill is-${ticket.status}`}
                              >
                                {STATUS_LABELS[ticket.status] ?? ticket.status}
                              </span>
                            </div>
                            <strong className="dock-ticket-title">
                              {ticket.title}
                            </strong>
                            <span className="dock-ticket-meta">
                              发起：{ticket.requester_name ?? "我"}
                              {ticket.approver_name
                                ? ` · 审批：${ticket.approver_name}`
                                : ""}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            )}

            {activeTab === "activity" && (
              <div className="dock-stack">
                <section className="dock-card">
                  <div className="dock-card-head">
                    <span>助手执行轨迹</span>
                    <span className={`dock-pill ${isStreaming ? "is-ok" : ""}`}>
                      {isStreaming ? "运行中…" : "空闲"}
                    </span>
                  </div>
                  {toolSteps.length === 0 ? (
                    <p className="dock-muted">
                      当助手调用知识检索、工单查询或草拟服务工单时，每一步的执行与耗时都会实时呈现在这里。
                    </p>
                  ) : (
                    <ol className="dock-step-list">
                      {toolSteps.map((step) => (
                        <li key={step.tool_call_id} className="dock-step-item">
                          <span
                            className={`dock-step-dot is-${step.status}`}
                            aria-hidden="true"
                          />
                          <div className="dock-step-body">
                            <div className="dock-step-head">
                              <strong>
                                {getToolDisplayName(step.tool_name, devMode)}
                              </strong>
                              {typeof step.duration_ms === "number" && (
                                <span className="dock-chip">
                                  {step.duration_ms}ms
                                </span>
                              )}
                            </div>
                            {step.summary && (
                              <p className="dock-item-preview">{step.summary}</p>
                            )}
                          </div>
                        </li>
                      ))}
                    </ol>
                  )}
                </section>
              </div>
            )}
          </ScrollAreaContent>
        </ScrollAreaViewport>
        <ScrollAreaScrollbar orientation="vertical" className="scroll-bar">
          <ScrollAreaThumb className="scroll-thumb" />
        </ScrollAreaScrollbar>
      </ScrollArea>
    </aside>
  );
}
