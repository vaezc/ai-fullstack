"use client";

import { useState, type FormEvent } from "react";
import { Button } from "@ui-sdk/react/button";
import { Input } from "@ui-sdk/react/input";
import {
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import { TabsPanel } from "@ui-sdk/react/tabs";
import type { PublicUser, ServiceTicket } from "@/lib/types";

type TicketPanelProps = {
  currentUser: PublicUser | null;
  authChecking: boolean;
  tickets: ServiceTicket[];
  loading: boolean;
  onBackToChat: () => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onCreateTicket: (payload: {
    category: "it_support" | "hr_service" | "admin_request";
    priority: "low" | "normal" | "high" | "urgent";
    title: string;
    description: string;
  }) => Promise<string | null>;
  onUpdateTicketStatus: (
    ticketId: string,
    status: "open" | "in_progress" | "resolved" | "cancelled"
  ) => Promise<string | null>;
};

const CATEGORY_LABELS: Record<string, string> = {
  it_support: "IT 支持",
  hr_service: "HR 服务",
  admin_request: "行政申请",
};

const PRIORITY_LABELS: Record<string, string> = {
  low: "低优先级",
  normal: "普通",
  high: "高优先级",
  urgent: "紧急",
};

const STATUS_LABELS: Record<string, string> = {
  open: "待受理",
  in_progress: "处理中",
  resolved: "已解决",
  cancelled: "已取消",
};

export function TicketPanel({
  currentUser,
  authChecking,
  tickets,
  loading,
  onBackToChat,
  onOpenLogin,
  onOpenRegister,
  onCreateTicket,
  onUpdateTicketStatus,
}: TicketPanelProps) {
  const [category, setCategory] = useState<
    "it_support" | "hr_service" | "admin_request"
  >("it_support");
  const [priority, setPriority] = useState<"low" | "normal" | "high" | "urgent">(
    "normal"
  );
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedTitle = title.trim();
    const trimmedDesc = description.trim();
    if (!trimmedTitle || !trimmedDesc) {
      setFormError("请填写工单标题与详细说明。");
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      const err = await onCreateTicket({
        category,
        priority,
        title: trimmedTitle,
        description: trimmedDesc,
      });
      if (err) {
        setFormError(err);
      } else {
        setTitle("");
        setDescription("");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleStatusChange(
    ticketId: string,
    status: "open" | "in_progress" | "resolved" | "cancelled"
  ) {
    setUpdatingId(ticketId);
    setActionError(null);
    try {
      const err = await onUpdateTicketStatus(ticketId, status);
      if (err) setActionError(err);
    } finally {
      setUpdatingId(null);
    }
  }

  return (
    <TabsPanel className="stage-panel" value="tickets">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>企业服务工单台账</h1>
        </div>
        <div className="stage-actions">
          <Button className="secondary-sm-btn" onClick={onBackToChat}>
            返回对话
          </Button>
        </div>
      </header>

      <ScrollArea className="chat-scroll">
        <ScrollAreaViewport className="chat-viewport">
          <ScrollAreaContent className="knowledge-content">
            {authChecking ? (
              <div
                className="panel-loading-skeleton"
                role="status"
                aria-label="正在加载服务工单"
              >
                <div className="panel-skeleton-card">
                  <span className="skeleton-line is-lg" style={{ width: "30%" }} />
                  <span className="skeleton-line is-sm" style={{ width: "56%" }} />
                  <span className="skeleton-line" style={{ width: "100%", height: 36 }} />
                </div>
              </div>
            ) : !currentUser ? (
              <div className="knowledge-stage">
                <div className="knowledge-empty-card">
                  <span className="knowledge-badge">IT / HR 自助服务台</span>
                  <h2>AI 辅助填单 · 人工复核提交</h2>
                  <p>
                    登录后，你可以在对话中直接让 AI 帮你草拟 IT 支持、HR 服务或行政申请工单，经你确认审批后自动生成编号并写入台账。
                  </p>
                  <div className="knowledge-auth-actions">
                    <Button className="primary-sm-btn" onClick={onOpenLogin}>
                      登录账号
                    </Button>
                    <Button
                      className="secondary-sm-btn"
                      onClick={onOpenRegister}
                    >
                      注册账号
                    </Button>
                  </div>
                </div>
              </div>
            ) : (
              <>
                {actionError && (
                  <div className="knowledge-alert" role="alert">
                    {actionError}
                  </div>
                )}

                <div className="knowledge-grid">
                  <section className="knowledge-card" aria-label="手动提交服务工单">
                    <div className="knowledge-card-head">
                      <div>
                        <h2>新建服务工单</h2>
                        <p>
                          除了在对话中由 AI 触发人工审批提单，也可以直接在此提交 IT/HR/行政工单。
                        </p>
                      </div>
                    </div>

                    <form className="knowledge-form" onSubmit={handleSubmit}>
                      <div className="knowledge-field">
                        <label htmlFor="ticket-category">工单分类</label>
                        <select
                          id="ticket-category"
                          value={category}
                          onChange={(e) =>
                            setCategory(
                              e.target.value as
                                | "it_support"
                                | "hr_service"
                                | "admin_request"
                            )
                          }
                          disabled={submitting}
                        >
                          <option value="it_support">IT 支持（VPN / 账号 / 设备报修）</option>
                          <option value="hr_service">HR 服务（休假 / 证明 / 报销咨询）</option>
                          <option value="admin_request">行政申请（门禁 / 工位 / 办公用品）</option>
                        </select>
                      </div>

                      <div className="knowledge-field">
                        <label htmlFor="ticket-priority">优先级</label>
                        <select
                          id="ticket-priority"
                          value={priority}
                          onChange={(e) =>
                            setPriority(
                              e.target.value as
                                | "low"
                                | "normal"
                                | "high"
                                | "urgent"
                            )
                          }
                          disabled={submitting}
                        >
                          <option value="normal">普通</option>
                          <option value="high">高优先级</option>
                          <option value="urgent">紧急</option>
                          <option value="low">低优先级</option>
                        </select>
                      </div>

                      <div className="knowledge-field">
                        <label htmlFor="ticket-title">工单标题</label>
                        <Input
                          id="ticket-title"
                          value={title}
                          onChange={(e) => setTitle(e.target.value)}
                          placeholder="例如：申请开通公司内网 VPN 权限"
                          maxLength={200}
                          disabled={submitting}
                        />
                      </div>

                      <div className="knowledge-field">
                        <label htmlFor="ticket-desc">详细说明</label>
                        <textarea
                          id="ticket-desc"
                          className="knowledge-textarea"
                          rows={4}
                          value={description}
                          onChange={(e) => setDescription(e.target.value)}
                          placeholder="说明所在部门、具体故障或业务用途，便于 IT/HR 快速处理…"
                          disabled={submitting}
                        />
                      </div>

                      {formError && (
                        <div className="knowledge-alert" role="alert">
                          {formError}
                        </div>
                      )}

                      <div className="knowledge-form-actions">
                        <Button
                          className="primary-sm-btn"
                          type="submit"
                          disabled={submitting}
                        >
                          {submitting ? "正在提交…" : "提交工单"}
                        </Button>
                      </div>
                    </form>
                  </section>

                  <section className="knowledge-card" aria-label="我的服务工单列表">
                    <div className="knowledge-card-head">
                      <div>
                        <h2>已提交工单（{tickets.length}）</h2>
                        <p>
                          记录你提交的 IT / HR / 行政服务工单，支持跟踪与流转受理状态（待受理 → 处理中 → 已解决）。
                        </p>
                      </div>
                    </div>

                    {loading ? (
                      <p className="knowledge-empty-text">正在加载工单台账…</p>
                    ) : tickets.length === 0 ? (
                      <p className="knowledge-empty-text">
                        暂无服务工单。你可以回到对话页，试试点击快捷提问让 AI 帮你草拟并审批提交第一张 IT 工单。
                      </p>
                    ) : (
                      <ul className="ticket-list">
                        {tickets.map((ticket) => (
                          <li key={ticket.id} className="ticket-item">
                            <div className="ticket-item-main">
                              <div className="ticket-header">
                                <strong className="ticket-title">{ticket.title}</strong>
                                <span className="model-chip">
                                  {ticket.ticket_no}
                                </span>
                                <span
                                  className={`ticket-status-pill is-${ticket.status}`}
                                >
                                  状态：{STATUS_LABELS[ticket.status] ?? ticket.status}
                                </span>
                              </div>
                              <div className="ticket-meta-row">
                                <span>
                                  {CATEGORY_LABELS[ticket.category] ?? ticket.category}
                                </span>
                                <span aria-hidden="true">·</span>
                                <span>
                                  {PRIORITY_LABELS[ticket.priority] ?? ticket.priority}
                                </span>
                                <span aria-hidden="true">·</span>
                                <span>
                                  {ticket.agent_run_id ? "AI 审批提单" : "手动提交"}
                                </span>
                              </div>
                              <p className="ticket-desc">{ticket.description}</p>
                            </div>
                            <div className="ticket-actions">
                              {ticket.status === "open" && (
                                <Button
                                  className="secondary-sm-btn"
                                  disabled={updatingId === ticket.id}
                                  onClick={() =>
                                    void handleStatusChange(
                                      ticket.id,
                                      "in_progress"
                                    )
                                  }
                                >
                                  开始处理
                                </Button>
                              )}
                              {(ticket.status === "open" ||
                                ticket.status === "in_progress") && (
                                <Button
                                  className="primary-sm-btn"
                                  disabled={updatingId === ticket.id}
                                  onClick={() =>
                                    void handleStatusChange(
                                      ticket.id,
                                      "resolved"
                                    )
                                  }
                                >
                                  标记已解决
                                </Button>
                              )}
                              {ticket.status === "open" && (
                                <Button
                                  className="ghost-sm-btn"
                                  disabled={updatingId === ticket.id}
                                  onClick={() =>
                                    void handleStatusChange(
                                      ticket.id,
                                      "cancelled"
                                    )
                                  }
                                >
                                  取消
                                </Button>
                              )}
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                </div>
              </>
            )}
          </ScrollAreaContent>
        </ScrollAreaViewport>
        <ScrollAreaScrollbar orientation="vertical" className="scroll-bar">
          <ScrollAreaThumb className="scroll-thumb" />
        </ScrollAreaScrollbar>
      </ScrollArea>
    </TabsPanel>
  );
}
