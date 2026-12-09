"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { createAgent } from "@ui-sdk/react/agent";
import { Avatar, AvatarFallback } from "@ui-sdk/react/avatar";
import { Button } from "@ui-sdk/react/button";
import { Preferences, usePreference } from "@ui-sdk/react/preferences";
import {
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from "@ui-sdk/react/segmented-control";
import { Switch, SwitchThumb } from "@ui-sdk/react/switch";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@ui-sdk/react/tabs";
import { Textarea } from "@ui-sdk/react/textarea";
import { DevInspectorDrawer } from "./dev-inspector-drawer";
import { RegisterDialog } from "./register-dialog";
import { colorScheme } from "./theme";
import {
  API_BASE,
  type ChatMessage,
  type Conversation,
  type HealthSnapshot,
  type PublicUser,
  type RequestLogEntry,
} from "./types";

type ViewMode = "chat" | "knowledge";

const SUGGESTED_PROMPTS = [
  "总结这个全栈项目的边界和核心模块分工",
  "解释 SQLAlchemy 异步 Session 与连接池配置",
  "设计一份适合技术文档的 RAG 分块策略",
];

function createId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function createInitialConversation(): Conversation {
  return {
    id: "conv-initial",
    title: "新对话",
    model: "gpt-4o-mini",
    updatedAt: new Date().toISOString(),
    messages: [],
  };
}

function getUserInitial(user: PublicUser): string {
  const source = (user.display_name || user.email || "U").trim();
  return source.slice(0, 1).toUpperCase();
}

export function Workspace() {
  const [activeView, setActiveView] = useState<ViewMode>("chat");
  const [conversations, setConversations] = useState<Conversation[]>(() => [
    createInitialConversation(),
  ]);
  const [activeConversationId, setActiveConversationId] =
    useState<string>("conv-initial");
  const [draft, setDraft] = useState("");
  const [ragEnabled, setRagEnabled] = useState(true);
  const [currentUser, setCurrentUser] = useState<PublicUser | null>(null);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [requestLogs, setRequestLogs] = useState<RequestLogEntry[]>([]);
  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthSnapshot>({
    checks: null,
    error: false,
    checking: true,
  });
  const { value: themeValue } = usePreference(colorScheme);

  useEffect(() => {
    createAgent();
  }, []);

  const checkHealth = useCallback(async () => {
    setHealth((prev) => ({ ...prev, checking: true, error: false }));
    try {
      const response = await fetch(`${API_BASE}/health/ready`, {
        cache: "no-store",
      });
      const data = await response.json();
      setHealth({
        checks: data.checks ?? {},
        error: !response.ok,
        checking: false,
      });
    } catch {
      setHealth({
        checks: null,
        error: true,
        checking: false,
      });
    }
  }, []);

  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  const activeConversation = useMemo(
    () =>
      conversations.find((item) => item.id === activeConversationId) ??
      conversations[0],
    [conversations, activeConversationId]
  );

  function handleCreateConversation() {
    const nextConversation: Conversation = {
      id: createId("conv"),
      title: "新对话",
      model: "gpt-4o-mini",
      updatedAt: new Date().toISOString(),
      messages: [],
    };
    setConversations((prev) => [nextConversation, ...prev]);
    setActiveConversationId(nextConversation.id);
    setActiveView("chat");
  }

  function appendMessages(targetConvId: string, additions: ChatMessage[], nextTitle?: string) {
    setConversations((prev) =>
      prev.map((conv) => {
        if (conv.id !== targetConvId) return conv;
        return {
          ...conv,
          title: nextTitle ?? conv.title,
          updatedAt: new Date().toISOString(),
          messages: [...conv.messages, ...additions],
        };
      })
    );
  }

  function sendMessage(rawText: string) {
    const content = rawText.trim();
    if (!content || !activeConversation) return;

    const now = new Date().toISOString();
    const userMessage: ChatMessage = {
      id: createId("msg"),
      role: "user",
      content,
      createdAt: now,
    };
    const assistantMessage: ChatMessage = {
      id: createId("msg"),
      role: "assistant",
      content: `已记录你的提问（当前${ragEnabled ? "已开启知识库检索" : "纯对话模式"}）。目前处于 Day 2 数据底座阶段，真实大模型 SSE 流式回复接口（/chat/stream）将在 Day 4 接入；你现在可以先通过「注册账号」与「链路调试」验证 PostgreSQL 与 Redis 真实持久化链路。`,
      createdAt: now,
      ragEnabled,
    };

    const nextTitle =
      activeConversation.title === "新对话"
        ? content.slice(0, 18) + (content.length > 18 ? "…" : "")
        : undefined;

    appendMessages(activeConversation.id, [userMessage, assistantMessage], nextTitle);
    setDraft("");
    setActiveView("chat");
  }

  function handleComposerSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    sendMessage(draft);
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      sendMessage(draft);
    }
  }

  function handleRequestLogged(log: RequestLogEntry) {
    setRequestLogs((prev) => [log, ...prev]);
    setSelectedLogId(log.id);
  }

  function handleRegistered(user: PublicUser, log: RequestLogEntry) {
    setCurrentUser(user);
    setRequestLogs((prev) => [log, ...prev]);
    setSelectedLogId(log.id);

    if (activeConversation) {
      const display = user.display_name || user.email;
      const systemNotice: ChatMessage = {
        id: createId("msg"),
        role: "system",
        content: `账号「${display}」(${user.email}) 已创建并写入 PostgreSQL。`,
        createdAt: new Date().toISOString(),
        requestLogId: log.id,
      };
      appendMessages(activeConversation.id, [systemNotice]);
    }
    setActiveView("chat");
  }

  function openInspectorForLog(logId?: string) {
    if (logId) {
      setSelectedLogId(logId);
    }
    setInspectorOpen(true);
  }

  const healthLabel = health.checking
    ? "检测连接中…"
    : health.error
      ? "后端未连接或降级"
      : "服务就绪";

  return (
    <Preferences preferences={[colorScheme]}>
      <div className="app-shell">
      <Tabs
        className="workspace-tabs"
        value={activeView}
        onValueChange={(value) => {
          if (value === "chat" || value === "knowledge") {
            setActiveView(value);
          }
        }}
      >
        <aside className="sidebar" aria-label="工作台导航与会话">
          <div className="sidebar-brand">
            <div className="brand-identity">
              <span className="brand-badge" aria-hidden="true">
                A
              </span>
              <div>
                <strong className="brand-name">ai-fullstack</strong>
                <span className="brand-sub">AI Workspace</span>
              </div>
            </div>
            <Button
              className="new-chat-btn"
              onClick={handleCreateConversation}
            >
              新建对话
            </Button>
          </div>

          <TabsList className="nav-tabs" aria-label="功能视图切换">
            <TabsTab className="nav-tab" value="chat">
              对话
            </TabsTab>
            <TabsTab className="nav-tab" value="knowledge">
              知识库
            </TabsTab>
          </TabsList>

          <div className="sidebar-section-label">最近会话</div>
          <ScrollArea className="conversation-scroll">
            <ScrollAreaViewport className="conversation-viewport">
              <ScrollAreaContent>
                <ul className="conversation-list" aria-label="会话列表">
                  {conversations.map((conv) => {
                    const isActive =
                      conv.id === activeConversation?.id && activeView === "chat";
                    return (
                      <li key={conv.id}>
                        <Button
                          className={`conversation-item ${isActive ? "is-active" : ""}`}
                          onClick={() => {
                            setActiveConversationId(conv.id);
                            setActiveView("chat");
                          }}
                        >
                          <span className="conversation-title">{conv.title}</span>
                          <span className="conversation-meta">
                            {conv.messages.length > 0
                              ? `${conv.messages.length} 条记录`
                              : conv.model}
                          </span>
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              </ScrollAreaContent>
            </ScrollAreaViewport>
            <ScrollAreaScrollbar className="scroll-bar">
              <ScrollAreaThumb className="scroll-thumb" />
            </ScrollAreaScrollbar>
          </ScrollArea>

          <div className="sidebar-footer">
            {currentUser ? (
              <div className="account-card">
                <Avatar className="user-avatar">
                  <AvatarFallback className="user-avatar-fallback">
                    {getUserInitial(currentUser)}
                  </AvatarFallback>
                </Avatar>
                <div className="account-info">
                  <strong>{currentUser.display_name || "已注册用户"}</strong>
                  <span>{currentUser.email}</span>
                </div>
                <Button
                  className="ghost-sm-btn"
                  onClick={() => setRegisterOpen(true)}
                >
                  新建账号
                </Button>
              </div>
            ) : (
              <div className="account-card is-guest">
                <div className="account-info">
                  <strong>未登录访客</strong>
                  <span>创建本地测试账号以持久化会话</span>
                </div>
                <Button
                  className="primary-sm-btn"
                  onClick={() => setRegisterOpen(true)}
                >
                  注册账号
                </Button>
              </div>
            )}

            <div className="theme-row">
              <span className="theme-label">外观</span>
              <SegmentedControl
                className="theme-control"
                aria-label="主题模式"
                value={themeValue}
                onValueChange={(next) => {
                  if (
                    next === "light" ||
                    next === "dark" ||
                    next === "system"
                  ) {
                    colorScheme.set(next);
                  }
                }}
              >
                <SegmentedControlIndicator className="theme-indicator" />
                <SegmentedControlItem className="theme-item" value="light">
                  浅色
                </SegmentedControlItem>
                <SegmentedControlItem className="theme-item" value="dark">
                  深色
                </SegmentedControlItem>
                <SegmentedControlItem className="theme-item" value="system">
                  跟随系统
                </SegmentedControlItem>
              </SegmentedControl>
            </div>

            <div className="status-bar">
              <span
                className={`status-indicator ${
                  health.checking ? "is-checking" : health.error ? "is-bad" : "is-ok"
                }`}
              >
                <span className="status-dot" aria-hidden="true" />
                {healthLabel}
              </span>
              <Button
                className="inspector-trigger-btn"
                onClick={() => openInspectorForLog()}
              >
                链路调试
                {requestLogs.length > 0 && (
                  <span className="count-pill">{requestLogs.length}</span>
                )}
              </Button>
            </div>
          </div>
        </aside>

        <main className="main-stage">
          <TabsPanel className="stage-panel" value="chat">
            <header className="stage-header">
              <div className="stage-title-group">
                <h1>{activeConversation?.title ?? "新对话"}</h1>
                <span className="model-chip">
                  {activeConversation?.model ?? "gpt-4o-mini"}
                </span>
              </div>
              <div className="stage-actions">
                <label className="rag-switch">
                  <span>知识库检索</span>
                  <Switch
                    checked={ragEnabled}
                    onCheckedChange={(checked) => setRagEnabled(checked)}
                  >
                    <SwitchThumb className="switch-thumb" />
                  </Switch>
                </label>
                {currentUser ? (
                  <span className="user-pill" title={currentUser.email}>
                    {currentUser.display_name || currentUser.email}
                  </span>
                ) : (
                  <Button
                    className="secondary-sm-btn"
                    onClick={() => setRegisterOpen(true)}
                  >
                    注册账号
                  </Button>
                )}
              </div>
            </header>

            <ScrollArea className="chat-scroll">
              <ScrollAreaViewport className="chat-viewport">
                <ScrollAreaContent className="chat-content">
                  {!activeConversation || activeConversation.messages.length === 0 ? (
                    <div className="chat-empty">
                      <div className="chat-empty-badge">AI Workspace</div>
                      <h2>你好，今天想处理什么？</h2>
                      <p>
                        这是一个基于 Next.js + FastAPI + pgvector 构建的全栈 AI 工作台。你可以直接发起提问，或在侧边栏创建真实测试账号。
                      </p>
                      <div className="prompt-grid" role="group" aria-label="快捷提问">
                        {SUGGESTED_PROMPTS.map((prompt) => (
                          <Button
                            key={prompt}
                            className="prompt-card"
                            onClick={() => sendMessage(prompt)}
                          >
                            <span>{prompt}</span>
                            <span aria-hidden="true">↗</span>
                          </Button>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <ol className="message-list" aria-label="对话消息记录">
                      {activeConversation.messages.map((message) => (
                        <li
                          key={message.id}
                          className={`message-item is-${message.role}`}
                        >
                          {message.role === "system" ? (
                            <div className="system-event-card" role="status">
                              <span className="system-event-text">{message.content}</span>
                              {message.requestLogId && (
                                <Button
                                  className="inline-link-btn"
                                  onClick={() => openInspectorForLog(message.requestLogId)}
                                >
                                  查看请求链路
                                </Button>
                              )}
                            </div>
                          ) : (
                            <article className="message-bubble">
                              <header className="message-meta">
                                <span>
                                  {message.role === "user"
                                    ? currentUser?.display_name || "你"
                                    : "AI 助手"}
                                </span>
                                {message.role === "assistant" &&
                                  typeof message.ragEnabled === "boolean" && (
                                    <span className="rag-tag">
                                      {message.ragEnabled ? "RAG 已启用" : "纯模型"}
                                    </span>
                                  )}
                              </header>
                              <p>{message.content}</p>
                            </article>
                          )}
                        </li>
                      ))}
                    </ol>
                  )}
                </ScrollAreaContent>
              </ScrollAreaViewport>
              <ScrollAreaScrollbar className="scroll-bar">
                <ScrollAreaThumb className="scroll-thumb" />
              </ScrollAreaScrollbar>
            </ScrollArea>

            <div className="composer-dock">
              <form className="composer-form" onSubmit={handleComposerSubmit}>
                <Textarea
                  className="composer-input"
                  autoResize
                  rows={1}
                  value={draft}
                  onChange={(event: ChangeEvent<HTMLTextAreaElement>) =>
                    setDraft(event.target.value)
                  }
                  onKeyDown={handleComposerKeyDown}
                  aria-label="输入消息"
                  placeholder="输入问题，按 Enter 发送，Shift + Enter 换行…"
                />
                <div className="composer-toolbar">
                  <span className="composer-hint">
                    {ragEnabled
                      ? "将优先检索 pgvector 知识库片段"
                      : "未启用知识库检索"}
                  </span>
                  <Button
                    className="send-btn"
                    type="submit"
                    disabled={draft.trim().length === 0}
                  >
                    发送
                  </Button>
                </div>
              </form>
            </div>
          </TabsPanel>

          <TabsPanel className="stage-panel" value="knowledge">
            <header className="stage-header">
              <div className="stage-title-group">
                <h1>知识库文档</h1>
                <span className="model-chip">pgvector · HNSW · 1536d</span>
              </div>
              <div className="stage-actions">
                <Button
                  className="secondary-sm-btn"
                  onClick={() => setActiveView("chat")}
                >
                  返回对话
                </Button>
              </div>
            </header>

            <div className="knowledge-stage">
              <div className="knowledge-empty-card">
                <span className="knowledge-badge">RAG 向量检索库</span>
                <h2>文档索引已就绪</h2>
                <p>
                  PostgreSQL 中的 <code>documents</code> 与 <code>document_chunks</code>（HNSW 余弦索引）表已迁移完成。文档上传、切片与向量入库接口将在 Day 5 接入此处。
                </p>
                <div className="knowledge-specs">
                  <div>
                    <span>支持格式</span>
                    <strong>PDF / Markdown / TXT</strong>
                  </div>
                  <div>
                    <span>向量维度</span>
                    <strong>1536 dims (cosine)</strong>
                  </div>
                  <div>
                    <span>约束策略</span>
                    <strong>文档级联删除 &amp; 分块去重</strong>
                  </div>
                </div>
              </div>
            </div>
          </TabsPanel>
        </main>
      </Tabs>

      <RegisterDialog
        open={registerOpen}
        onOpenChange={setRegisterOpen}
        apiBase={API_BASE}
        onRegistered={handleRegistered}
        onRequestLogged={handleRequestLogged}
      />

      <DevInspectorDrawer
        open={inspectorOpen}
        onOpenChange={setInspectorOpen}
        health={health}
        onRefreshHealth={() => void checkHealth()}
        logs={requestLogs}
        selectedLogId={selectedLogId}
        onSelectLog={setSelectedLogId}
      />
      </div>
    </Preferences>
  );
}
