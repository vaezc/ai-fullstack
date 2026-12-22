"use client";

import { useMemo, useState, type FormEvent } from "react";
import { Button } from "@ui-sdk/react/button";
import {
  Dialog,
  DialogBackdrop,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@ui-sdk/react/dialog";
import { Input } from "@ui-sdk/react/input";
import {
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import { TabsPanel } from "@ui-sdk/react/tabs";
import type {
  PublicUser,
  ServiceTicket,
  TicketScope,
  TicketStatus,
} from "@/lib/types";

type TicketPanelProps = {
  currentUser: PublicUser | null;
  authChecking: boolean;
  tickets: ServiceTicket[];
  scope: TicketScope;
  pendingApprovalCount: number;
  loading: boolean;
  onBackToChat: () => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onScopeChange: (scope: TicketScope) => void;
  onRefreshTickets: () => void;
  onCreateTicket: (payload: {
    category: "it_support" | "hr_service" | "admin_request";
    priority: "low" | "normal" | "high" | "urgent";
    title: string;
    description: string;
  }) => Promise<string | null>;
  onReviewTicket: (
    ticketId: string,
    decision: "approved" | "rejected",
    comment?: string
  ) => Promise<string | null>;
  onUpdateTicketStatus: (
    ticketId: string,
    status: TicketStatus,
    note?: string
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
  pending_approval: "待审批",
  open: "待受理",
  in_progress: "处理中",
  resolved: "已解决",
  rejected: "已驳回",
  cancelled: "已取消",
};

const ROLE_LABELS: Record<string, string> = {
  employee: "普通员工",
  approver: "审批人 / 服务台",
  admin: "系统管理员",
};

const TIMELINE_ACTION_LABELS: Record<string, string> = {
  submitted: "提交工单",
  approved: "审批通过",
  rejected: "审批驳回",
  in_progress: "开始受理",
  resolved: "标记已解决",
  cancelled: "撤回工单",
};

function formatDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function TicketPanel({
  currentUser,
  authChecking,
  tickets,
  scope,
  pendingApprovalCount,
  loading,
  onBackToChat,
  onOpenLogin,
  onOpenRegister,
  onScopeChange,
  onRefreshTickets,
  onCreateTicket,
  onReviewTicket,
  onUpdateTicketStatus,
}: TicketPanelProps) {
  const [createOpen, setCreateOpen] = useState(false);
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

  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [reviewComment, setReviewComment] = useState("");
  const [processNote, setProcessNote] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  const isApprover =
    currentUser?.role === "approver" || currentUser?.role === "admin";

  const statusCounts = useMemo(() => {
    const counts = {
      all: tickets.length,
      pending_approval: 0,
      open: 0,
      in_progress: 0,
      resolved: 0,
      rejected: 0,
      cancelled: 0,
    };
    for (const item of tickets) {
      if (item.status in counts) {
        counts[item.status as keyof typeof counts] += 1;
      }
    }
    return counts;
  }, [tickets]);

  const filteredTickets = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return tickets.filter((ticket) => {
      if (statusFilter !== "all" && ticket.status !== statusFilter) {
        return false;
      }
      if (categoryFilter !== "all" && ticket.category !== categoryFilter) {
        return false;
      }
      if (q) {
        const haystack = [
          ticket.ticket_no,
          ticket.title,
          ticket.description,
          ticket.requester_name ?? "",
          ticket.approver_name ?? "",
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [tickets, statusFilter, categoryFilter, searchQuery]);

  const selectedTicket = useMemo(() => {
    if (filteredTickets.length === 0) return null;
    if (selectedId) {
      const found = filteredTickets.find((item) => item.id === selectedId);
      if (found) return found;
    }
    return filteredTickets[0];
  }, [filteredTickets, selectedId]);

  const isOwnerOfSelected = Boolean(
    selectedTicket &&
      currentUser &&
      (selectedTicket.requester_id
        ? selectedTicket.requester_id === currentUser.id
        : true)
  );
  const canReviewSelected = Boolean(
    selectedTicket &&
      isApprover &&
      !isOwnerOfSelected &&
      selectedTicket.status === "pending_approval"
  );
  const canProcessSelected = Boolean(
    selectedTicket &&
      isApprover &&
      !isOwnerOfSelected &&
      (selectedTicket.status === "open" || selectedTicket.status === "in_progress")
  );
  const canCancelSelected = Boolean(
    selectedTicket &&
      isOwnerOfSelected &&
      (selectedTicket.status === "pending_approval" ||
        selectedTicket.status === "open")
  );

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
        setCreateOpen(false);
        setStatusFilter("all");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleReview(
    ticketId: string,
    decision: "approved" | "rejected"
  ) {
    setUpdatingId(ticketId);
    setActionError(null);
    try {
      const err = await onReviewTicket(ticketId, decision, reviewComment);
      if (err) {
        setActionError(err);
      } else {
        setReviewComment("");
      }
    } finally {
      setUpdatingId(null);
    }
  }

  async function handleStatusChange(ticketId: string, status: TicketStatus) {
    setUpdatingId(ticketId);
    setActionError(null);
    try {
      const err = await onUpdateTicketStatus(ticketId, status, processNote);
      if (err) {
        setActionError(err);
      } else {
        setProcessNote("");
      }
    } finally {
      setUpdatingId(null);
    }
  }

  return (
    <TabsPanel className="stage-panel" value="tickets">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>企业服务工单台账</h1>
          {currentUser && (
            <span
              className={`ticket-role-badge ${
                isApprover ? "is-approver" : "is-employee"
              }`}
            >
              {ROLE_LABELS[currentUser.role ?? "employee"] ?? "普通员工"}
            </span>
          )}
        </div>
        <div className="stage-actions">
          {currentUser && (
            <>
              <Button
                className="secondary-sm-btn"
                onClick={onRefreshTickets}
                disabled={loading}
              >
                {loading ? "刷新中…" : "刷新"}
              </Button>
              <Button
                className="primary-sm-btn"
                onClick={() => {
                  setFormError(null);
                  setCreateOpen(true);
                }}
              >
                + 新建工单
              </Button>
            </>
          )}
          <Button className="secondary-sm-btn" onClick={onBackToChat}>
            返回对话
          </Button>
        </div>
      </header>

      <ScrollArea className="chat-scroll">
        <ScrollAreaViewport className="chat-viewport">
          <ScrollAreaContent className="ticket-desk-content">
            {authChecking ? (
              <div
                className="panel-loading-skeleton"
                role="status"
                aria-label="正在加载服务工单"
              >
                <div className="panel-skeleton-card">
                  <span
                    className="skeleton-line is-lg"
                    style={{ width: "30%" }}
                  />
                  <span
                    className="skeleton-line is-sm"
                    style={{ width: "56%" }}
                  />
                  <span
                    className="skeleton-line"
                    style={{ width: "100%", height: 36 }}
                  />
                </div>
              </div>
            ) : !currentUser ? (
              <div className="knowledge-stage">
                <div className="knowledge-empty-card">
                  <span className="knowledge-badge">IT / HR 自助服务台</span>
                  <h2>AI 辅助填单 · 角色分离审批</h2>
                  <p>
                    登录后，你可以由 AI 协助草拟 IT 支持、HR 服务或行政申请工单，本人复核提交后进入审批队列，由审批人账号审核并受理流转。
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
              <div className="ticket-desk-shell">
                <div className="ticket-desk-topbar">
                  {isApprover ? (
                    <div
                      className="ticket-scope-tabs"
                      role="tablist"
                      aria-label="工单队列视角"
                    >
                      <button
                        type="button"
                        role="tab"
                        aria-selected={scope === "pending_approval"}
                        className={`ticket-scope-tab ${
                          scope === "pending_approval" ? "is-active" : ""
                        }`}
                        onClick={() => {
                          setStatusFilter("all");
                          onScopeChange("pending_approval");
                        }}
                      >
                        待我审批
                        {pendingApprovalCount > 0 && (
                          <span className="ticket-scope-badge">
                            {pendingApprovalCount}
                          </span>
                        )}
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={scope === "all"}
                        className={`ticket-scope-tab ${
                          scope === "all" ? "is-active" : ""
                        }`}
                        onClick={() => {
                          setStatusFilter("all");
                          onScopeChange("all");
                        }}
                      >
                        全部服务工单
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={scope === "mine"}
                        className={`ticket-scope-tab ${
                          scope === "mine" ? "is-active" : ""
                        }`}
                        onClick={() => {
                          setStatusFilter("all");
                          onScopeChange("mine");
                        }}
                      >
                        我提交的
                      </button>
                    </div>
                  ) : (
                    <div className="ticket-role-banner">
                      <span>
                        当前为<strong>普通员工</strong>视角：提交的工单将进入审批队列，由「审批人 / 服务台」账号审核与受理（遵循职责分离，发起人不可自审）。
                      </span>
                    </div>
                  )}
                </div>

                <div className="ticket-kpi-grid" aria-label="工单状态概览">
                  <button
                    type="button"
                    className={`ticket-kpi-card ${
                      statusFilter === "pending_approval" ? "is-active" : ""
                    }`}
                    onClick={() =>
                      setStatusFilter((prev) =>
                        prev === "pending_approval" ? "all" : "pending_approval"
                      )
                    }
                  >
                    <span className="ticket-kpi-label">待审批</span>
                    <strong className="ticket-kpi-value is-pending">
                      {statusCounts.pending_approval}
                    </strong>
                  </button>
                  <button
                    type="button"
                    className={`ticket-kpi-card ${
                      statusFilter === "open" ? "is-active" : ""
                    }`}
                    onClick={() =>
                      setStatusFilter((prev) =>
                        prev === "open" ? "all" : "open"
                      )
                    }
                  >
                    <span className="ticket-kpi-label">待受理</span>
                    <strong className="ticket-kpi-value is-open">
                      {statusCounts.open}
                    </strong>
                  </button>
                  <button
                    type="button"
                    className={`ticket-kpi-card ${
                      statusFilter === "in_progress" ? "is-active" : ""
                    }`}
                    onClick={() =>
                      setStatusFilter((prev) =>
                        prev === "in_progress" ? "all" : "in_progress"
                      )
                    }
                  >
                    <span className="ticket-kpi-label">处理中</span>
                    <strong className="ticket-kpi-value is-progress">
                      {statusCounts.in_progress}
                    </strong>
                  </button>
                  <button
                    type="button"
                    className={`ticket-kpi-card ${
                      statusFilter === "resolved" ? "is-active" : ""
                    }`}
                    onClick={() =>
                      setStatusFilter((prev) =>
                        prev === "resolved" ? "all" : "resolved"
                      )
                    }
                  >
                    <span className="ticket-kpi-label">已解决</span>
                    <strong className="ticket-kpi-value is-resolved">
                      {statusCounts.resolved}
                    </strong>
                  </button>
                </div>

                <div className="ticket-filter-bar">
                  <div className="ticket-filter-pills">
                    {[
                      ["all", `全部 (${statusCounts.all})`],
                      ["pending_approval", "待审批"],
                      ["open", "待受理"],
                      ["in_progress", "处理中"],
                      ["resolved", "已解决"],
                      ["rejected", "已驳回"],
                      ["cancelled", "已取消"],
                    ].map(([val, label]) => (
                      <button
                        key={val}
                        type="button"
                        className={`ticket-filter-pill ${
                          statusFilter === val ? "is-active" : ""
                        }`}
                        onClick={() => setStatusFilter(val)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <div className="ticket-filter-controls">
                    <select
                      aria-label="按分类筛选"
                      className="ticket-filter-select"
                      value={categoryFilter}
                      onChange={(e) => setCategoryFilter(e.target.value)}
                    >
                      <option value="all">全部分类</option>
                      <option value="it_support">IT 支持</option>
                      <option value="hr_service">HR 服务</option>
                      <option value="admin_request">行政申请</option>
                    </select>
                    <Input
                      className="ticket-search-input"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="搜索编号、标题或发起人…"
                      aria-label="搜索工单"
                    />
                  </div>
                </div>

                {actionError && (
                  <div className="knowledge-alert" role="alert">
                    {actionError}
                  </div>
                )}

                {loading ? (
                  <div className="ticket-empty-state">
                    <p className="knowledge-empty-text">正在加载工单台账…</p>
                  </div>
                ) : filteredTickets.length === 0 ? (
                  <div className="ticket-empty-state">
                    <h3>
                      {tickets.length === 0
                        ? scope === "pending_approval"
                          ? "当前没有待你审批的工单"
                          : "暂无服务工单"
                        : "没有符合当前筛选条件的工单"}
                    </h3>
                    <p>
                      {tickets.length === 0
                        ? scope === "pending_approval"
                          ? "所有待审批工单均已处理完毕，你可以切换到「全部服务工单」查看历史记录。"
                          : "你可以点击右上角「+ 新建工单」，或在对话中让 AI 帮你草拟第一张企业服务工单。"
                        : "尝试切换状态筛选或清空搜索关键词。"}
                    </p>
                  </div>
                ) : (
                  <div className="ticket-workspace-split">
                    <ul className="ticket-list-pane" aria-label="工单列表">
                      {filteredTickets.map((ticket) => {
                        const isSelected = selectedTicket?.id === ticket.id;
                        return (
                          <li key={ticket.id}>
                            <button
                              type="button"
                              className={`ticket-list-card ${
                                isSelected ? "is-selected" : ""
                              }`}
                              onClick={() => {
                                setSelectedId(ticket.id);
                                setActionError(null);
                              }}
                            >
                              <div className="ticket-card-top">
                                <span className="model-chip">
                                  {ticket.ticket_no}
                                </span>
                                <span
                                  className={`ticket-status-pill is-${ticket.status}`}
                                >
                                  {STATUS_LABELS[ticket.status] ?? ticket.status}
                                </span>
                                <span
                                  className={`ticket-priority-dot is-${ticket.priority}`}
                                >
                                  {PRIORITY_LABELS[ticket.priority] ??
                                    ticket.priority}
                                </span>
                              </div>
                              <strong className="ticket-card-title">
                                {ticket.title}
                              </strong>
                              <p className="ticket-card-excerpt">
                                {ticket.description}
                              </p>
                              <div className="ticket-card-foot">
                                <span>
                                  {CATEGORY_LABELS[ticket.category] ??
                                    ticket.category}
                                </span>
                                <span aria-hidden="true">·</span>
                                <span>
                                  发起：{ticket.requester_name ?? "我"}
                                </span>
                                <span aria-hidden="true">·</span>
                                <span>{formatDateTime(ticket.created_at)}</span>
                              </div>
                            </button>
                          </li>
                        );
                      })}
                    </ul>

                    {selectedTicket && (
                      <section
                        className="ticket-detail-pane"
                        aria-label="工单详情与审批"
                      >
                        <div className="ticket-detail-head">
                          <div className="ticket-detail-badges">
                            <span className="model-chip">
                              {selectedTicket.ticket_no}
                            </span>
                            <span
                              className={`ticket-status-pill is-${selectedTicket.status}`}
                            >
                              状态：
                              {STATUS_LABELS[selectedTicket.status] ??
                                selectedTicket.status}
                            </span>
                            <span
                              className={`ticket-priority-dot is-${selectedTicket.priority}`}
                            >
                              {PRIORITY_LABELS[selectedTicket.priority] ??
                                selectedTicket.priority}
                            </span>
                            <span className="ticket-source-chip">
                              {selectedTicket.agent_run_id
                                ? "AI 复核提单"
                                : "手动提交"}
                            </span>
                          </div>
                          <h2 className="ticket-detail-title">
                            {selectedTicket.title}
                          </h2>
                        </div>

                        <div className="ticket-people-grid">
                          <div className="ticket-person-cell">
                            <span className="ticket-person-label">发起人</span>
                            <strong>
                              {selectedTicket.requester_name ??
                                currentUser.display_name ??
                                currentUser.email}
                            </strong>
                          </div>
                          <div className="ticket-person-cell">
                            <span className="ticket-person-label">审批人</span>
                            <strong>
                              {selectedTicket.approver_name ?? "待审批人审核"}
                            </strong>
                          </div>
                          <div className="ticket-person-cell">
                            <span className="ticket-person-label">受理人</span>
                            <strong>
                              {selectedTicket.assignee_name ?? "待服务台接单"}
                            </strong>
                          </div>
                          <div className="ticket-person-cell">
                            <span className="ticket-person-label">提交时间</span>
                            <strong>
                              {formatDateTime(selectedTicket.created_at)}
                            </strong>
                          </div>
                        </div>

                        <div className="ticket-detail-section">
                          <h3>工单详情</h3>
                          <p className="ticket-detail-desc">
                            {selectedTicket.description}
                          </p>
                        </div>

                        {selectedTicket.approval_comment && (
                          <div className="ticket-detail-section">
                            <h3>审批意见</h3>
                            <div className="ticket-approval-note">
                              <p>{selectedTicket.approval_comment}</p>
                              <span>
                                {selectedTicket.approver_name ?? "审批人"} ·{" "}
                                {formatDateTime(selectedTicket.approved_at)}
                              </span>
                            </div>
                          </div>
                        )}

                        <div className="ticket-detail-section">
                          <h3>审批与流转操作</h3>

                          {canReviewSelected ? (
                            <div className="ticket-action-box">
                              <textarea
                                className="knowledge-textarea"
                                rows={2}
                                value={reviewComment}
                                onChange={(e) =>
                                  setReviewComment(e.target.value)
                                }
                                placeholder="填写审批意见（可选，驳回时建议说明原因）…"
                                disabled={updatingId === selectedTicket.id}
                              />
                              <div className="ticket-action-buttons">
                                <Button
                                  className="primary-sm-btn"
                                  disabled={updatingId === selectedTicket.id}
                                  onClick={() =>
                                    void handleReview(
                                      selectedTicket.id,
                                      "approved"
                                    )
                                  }
                                >
                                  同意通过
                                </Button>
                                <Button
                                  className="danger-sm-btn"
                                  disabled={updatingId === selectedTicket.id}
                                  onClick={() =>
                                    void handleReview(
                                      selectedTicket.id,
                                      "rejected"
                                    )
                                  }
                                >
                                  驳回工单
                                </Button>
                              </div>
                            </div>
                          ) : canProcessSelected ? (
                            <div className="ticket-action-box">
                              <textarea
                                className="knowledge-textarea"
                                rows={2}
                                value={processNote}
                                onChange={(e) => setProcessNote(e.target.value)}
                                placeholder="填写受理进展或解决说明（可选）…"
                                disabled={updatingId === selectedTicket.id}
                              />
                              <div className="ticket-action-buttons">
                                {selectedTicket.status === "open" && (
                                  <Button
                                    className="secondary-sm-btn"
                                    disabled={updatingId === selectedTicket.id}
                                    onClick={() =>
                                      void handleStatusChange(
                                        selectedTicket.id,
                                        "in_progress"
                                      )
                                    }
                                  >
                                    接单开始处理
                                  </Button>
                                )}
                                <Button
                                  className="primary-sm-btn"
                                  disabled={updatingId === selectedTicket.id}
                                  onClick={() =>
                                    void handleStatusChange(
                                      selectedTicket.id,
                                      "resolved"
                                    )
                                  }
                                >
                                  标记已解决
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <div className="ticket-sod-notice">
                              {selectedTicket.status === "pending_approval" &&
                                isOwnerOfSelected && (
                                  <p>
                                    你是该工单的发起人。根据<strong>职责分离</strong>规则，发起人不能审批自己提交的工单，请等待其他「审批人」账号审核。
                                  </p>
                                )}
                              {selectedTicket.status === "open" &&
                                isOwnerOfSelected && (
                                  <p>
                                    工单已审批通过，正在等待 IT / HR 服务台接单处理。
                                  </p>
                                )}
                              {selectedTicket.status === "in_progress" &&
                                isOwnerOfSelected && (
                                  <p>
                                    工单正在由{" "}
                                    <strong>
                                      {selectedTicket.assignee_name ?? "服务台"}
                                    </strong>{" "}
                                    处理中。
                                  </p>
                                )}
                              {(selectedTicket.status === "resolved" ||
                                selectedTicket.status === "rejected" ||
                                selectedTicket.status === "cancelled") && (
                                <p>
                                  该工单已归档（
                                  {STATUS_LABELS[selectedTicket.status] ??
                                    selectedTicket.status}
                                  ），无待办操作。
                                </p>
                              )}
                              {canCancelSelected && (
                                <div className="ticket-action-buttons">
                                  <Button
                                    className="ghost-sm-btn"
                                    disabled={updatingId === selectedTicket.id}
                                    onClick={() =>
                                      void handleStatusChange(
                                        selectedTicket.id,
                                        "cancelled"
                                      )
                                    }
                                  >
                                    撤回工单
                                  </Button>
                                </div>
                              )}
                            </div>
                          )}
                        </div>

                        <div className="ticket-detail-section">
                          <h3>流转记录</h3>
                          {selectedTicket.timeline &&
                          selectedTicket.timeline.length > 0 ? (
                            <ol className="ticket-timeline">
                              {selectedTicket.timeline.map((evt, index) => (
                                <li
                                  key={`${evt.at}-${index}`}
                                  className="ticket-timeline-item"
                                >
                                  <span
                                    className={`ticket-timeline-dot is-${evt.action}`}
                                    aria-hidden="true"
                                  />
                                  <div className="ticket-timeline-body">
                                    <div className="ticket-timeline-head">
                                      <strong>
                                        {TIMELINE_ACTION_LABELS[evt.action] ??
                                          evt.action}
                                      </strong>
                                      <span className="ticket-timeline-actor">
                                        {evt.actor_name}
                                        {evt.actor_role
                                          ? `（${
                                              ROLE_LABELS[evt.actor_role] ??
                                              evt.actor_role
                                            }）`
                                          : ""}
                                      </span>
                                      <span className="ticket-timeline-time">
                                        {formatDateTime(evt.at)}
                                      </span>
                                    </div>
                                    {evt.note && (
                                      <p className="ticket-timeline-note">
                                        {evt.note}
                                      </p>
                                    )}
                                  </div>
                                </li>
                              ))}
                            </ol>
                          ) : (
                            <p className="ticket-timeline-empty">
                              工单创建于{" "}
                              {formatDateTime(selectedTicket.created_at)}
                            </p>
                          )}
                        </div>
                      </section>
                    )}
                  </div>
                )}
              </div>
            )}
          </ScrollAreaContent>
        </ScrollAreaViewport>
        <ScrollAreaScrollbar orientation="vertical" className="scroll-bar">
          <ScrollAreaThumb className="scroll-thumb" />
        </ScrollAreaScrollbar>
      </ScrollArea>

      <Dialog
        open={createOpen}
        onOpenChange={(nextOpen) => {
          if (!submitting) setCreateOpen(nextOpen);
        }}
        dismissible={!submitting}
      >
        <DialogBackdrop className="modal-backdrop" />
        <DialogContent
          className="modal-content ticket-create-modal"
          aria-busy={submitting}
        >
          <div className="modal-header">
            <div>
              <DialogTitle className="modal-title">新建服务工单</DialogTitle>
              <DialogDescription className="modal-description">
                提交后将自动进入审批队列，由审批人账号审核并分派受理。
              </DialogDescription>
            </div>
            <DialogClose
              className="icon-close-btn"
              aria-label="关闭新建工单弹窗"
              disabled={submitting}
            >
              <span aria-hidden="true">✕</span>
            </DialogClose>
          </div>

          <form className="knowledge-form" onSubmit={handleSubmit}>
            <div className="ticket-form-row">
              <div className="knowledge-field">
                <label htmlFor="ticket-category">工单分类</label>
                <select
                  id="ticket-category"
                  className="dialog-select"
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
                  <option value="it_support">IT 支持（VPN / 账号 / 报修）</option>
                  <option value="hr_service">HR 服务（休假 / 证明 / 报销）</option>
                  <option value="admin_request">行政申请（门禁 / 工位 / 物资）</option>
                </select>
              </div>

              <div className="knowledge-field">
                <label htmlFor="ticket-priority">优先级</label>
                <select
                  id="ticket-priority"
                  className="dialog-select"
                  value={priority}
                  onChange={(e) =>
                    setPriority(
                      e.target.value as "low" | "normal" | "high" | "urgent"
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
                placeholder="说明所在部门、具体故障或业务用途，便于审批人与服务台快速处理…"
                disabled={submitting}
              />
            </div>

            {formError && (
              <div className="knowledge-alert" role="alert">
                {formError}
              </div>
            )}

            <div className="modal-actions">
              <DialogClose className="secondary-btn" disabled={submitting}>
                取消
              </DialogClose>
              <Button
                className="primary-btn"
                type="submit"
                disabled={submitting}
              >
                {submitting ? "正在提交…" : "提交审批"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </TabsPanel>
  );
}
