"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { createAgent } from "@ui-sdk/react/agent";
import { Preferences, usePreference } from "@ui-sdk/react/preferences";
import { Tabs } from "@ui-sdk/react/tabs";
import { LoginDialog } from "@/components/auth/login-dialog";
import { RegisterDialog } from "@/components/auth/register-dialog";
import { DevInspectorDrawer } from "@/components/dev/dev-inspector-drawer";
import { createId } from "@/lib/api";
import { colorScheme } from "@/lib/theme";
import {
  API_BASE,
  type ApiResult,
  type ChatMessage,
  type Conversation,
  type HealthSnapshot,
  type PublicUser,
  type RequestLogEntry,
  type UsageSummary,
  type ViewMode,
} from "@/lib/types";
import { ChatPanel } from "./chat-panel";
import { KnowledgePanel } from "./knowledge-panel";
import { Sidebar } from "./sidebar";

function createInitialConversation(): Conversation {
  return {
    id: "conv-initial",
    title: "新对话",
    model: "gpt-4o-mini",
    updatedAt: new Date().toISOString(),
    messages: [],
  };
}

export function WorkspaceShell() {
  const [activeView, setActiveView] = useState<ViewMode>("chat");
  const [conversations, setConversations] = useState<Conversation[]>(() => [
    createInitialConversation(),
  ]);
  const [activeConversationId, setActiveConversationId] =
    useState<string>("conv-initial");
  const [draft, setDraft] = useState("");
  const [ragEnabled, setRagEnabled] = useState(true);
  const [currentUser, setCurrentUser] = useState<PublicUser | null>(null);
  const [usageSummary, setUsageSummary] = useState<UsageSummary | null>(null);
  const [usageLoading, setUsageLoading] = useState(false);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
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

  const fetchUsageSummary = useCallback(async (recordInLogs: boolean) => {
    setUsageLoading(true);
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/usage/summary`, {
        credentials: "include",
        cache: "no-store",
      });
      const result: ApiResult = await response.json();
      const durationMs = Math.round(performance.now() - started);

      if (recordInLogs) {
        const logEntry: RequestLogEntry = {
          id: createId("log"),
          method: "GET",
          path: "/usage/summary",
          status: response.status,
          durationMs,
          timestamp: new Date().toISOString(),
          requestSummary: { auth: "Cookie (HttpOnly)" },
          result,
        };
        setRequestLogs((prev) => [logEntry, ...prev]);
        setSelectedLogId(logEntry.id);
      }

      if (response.ok && result.summary) {
        setUsageSummary(result.summary);
      } else if (response.status === 401) {
        setCurrentUser(null);
        setUsageSummary(null);
      }
    } catch {
      // Keep current usage state unchanged when network fails.
    } finally {
      setUsageLoading(false);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  useEffect(() => {
    let cancelled = false;
    async function restoreSession() {
      try {
        const response = await fetch(`${API_BASE}/auth/me`, {
          credentials: "include",
          cache: "no-store",
        });
        if (!response.ok || cancelled) return;
        const data: ApiResult = await response.json();
        if (!cancelled && data.user) {
          setCurrentUser(data.user);
          void fetchUsageSummary(false);
        }
      } catch {
        // Ignore offline/initial unauthenticated probe errors.
      }
    }
    void restoreSession();
    return () => {
      cancelled = true;
    };
  }, [fetchUsageSummary]);

  const activeConversation = useMemo(
    () =>
      conversations.find((item) => item.id === activeConversationId) ??
      conversations[0],
    [conversations, activeConversationId]
  );

  function appendMessages(
    targetConvId: string,
    additions: ChatMessage[],
    nextTitle?: string
  ) {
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

  function handleSendMessage(rawText: string) {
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
      content: `已记录你的提问（当前${ragEnabled ? "已开启知识库检索" : "纯对话模式"}）。目前已完成认证鉴权与 Token 用量统计底座，真实大模型 SSE 流式回复接口（/chat/stream）将在 Day 4 接入。`,
      createdAt: now,
      ragEnabled,
    };

    const nextTitle =
      activeConversation.title === "新对话"
        ? content.slice(0, 18) + (content.length > 18 ? "…" : "")
        : undefined;

    appendMessages(
      activeConversation.id,
      [userMessage, assistantMessage],
      nextTitle
    );
    setDraft("");
    setActiveView("chat");
  }

  function handleRequestLogged(log: RequestLogEntry) {
    setRequestLogs((prev) => [log, ...prev]);
    setSelectedLogId(log.id);
  }

  function recordAuthEvent(
    user: PublicUser,
    log: RequestLogEntry,
    content: string
  ) {
    setCurrentUser(user);
    handleRequestLogged(log);
    if (activeConversation) {
      appendMessages(activeConversation.id, [
        {
          id: createId("msg"),
          role: "system",
          content,
          createdAt: new Date().toISOString(),
          requestLogId: log.id,
        },
      ]);
    }
    setActiveView("chat");
    void fetchUsageSummary(false);
  }

  function handleRegistered(user: PublicUser, log: RequestLogEntry) {
    const display = user.display_name || user.email;
    recordAuthEvent(
      user,
      log,
      `账号「${display}」(${user.email}) 已创建并写入 PostgreSQL。`
    );
  }

  function handleLoggedIn(user: PublicUser, log: RequestLogEntry) {
    const display = user.display_name || user.email;
    recordAuthEvent(
      user,
      log,
      `已登录「${display}」(${user.email})，HttpOnly JWT 会话生效中。`
    );
  }

  async function handleLogout() {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/auth/logout`, {
        method: "POST",
        credentials: "include",
      });
      const result: ApiResult = await response.json();
      const logEntry: RequestLogEntry = {
        id: createId("log"),
        method: "POST",
        path: "/auth/logout",
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { action: "clear_auth_cookie" },
        result,
      };
      handleRequestLogged(logEntry);
      if (activeConversation) {
        appendMessages(activeConversation.id, [
          {
            id: createId("msg"),
            role: "system",
            content: "已退出当前账号，登录 Cookie 已清除。",
            createdAt: new Date().toISOString(),
            requestLogId: logEntry.id,
          },
        ]);
      }
    } finally {
      setCurrentUser(null);
      setUsageSummary(null);
    }
  }

  function openInspectorForLog(logId?: string) {
    if (logId) {
      setSelectedLogId(logId);
    }
    setInspectorOpen(true);
  }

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
          <Sidebar
            activeView={activeView}
            conversations={conversations}
            activeConversationId={activeConversation?.id ?? ""}
            currentUser={currentUser}
            usageSummary={usageSummary}
            usageLoading={usageLoading}
            themeValue={themeValue}
            health={health}
            logCount={requestLogs.length}
            onCreateConversation={handleCreateConversation}
            onSelectConversation={(id) => {
              setActiveConversationId(id);
              setActiveView("chat");
            }}
            onOpenLogin={() => setLoginOpen(true)}
            onOpenRegister={() => setRegisterOpen(true)}
            onLogout={() => void handleLogout()}
            onRefreshUsage={() => void fetchUsageSummary(true)}
            onOpenInspector={() => openInspectorForLog()}
          />

          <main className="main-stage">
            <ChatPanel
              conversation={activeConversation}
              currentUser={currentUser}
              ragEnabled={ragEnabled}
              draft={draft}
              onRagChange={setRagEnabled}
              onDraftChange={setDraft}
              onSendMessage={handleSendMessage}
              onOpenLogin={() => setLoginOpen(true)}
              onOpenRegister={() => setRegisterOpen(true)}
              onOpenInspectorForLog={(logId) => openInspectorForLog(logId)}
            />

            <KnowledgePanel onBackToChat={() => setActiveView("chat")} />
          </main>
        </Tabs>

        <RegisterDialog
          open={registerOpen}
          onOpenChange={setRegisterOpen}
          apiBase={API_BASE}
          onRegistered={handleRegistered}
          onRequestLogged={handleRequestLogged}
        />

        <LoginDialog
          open={loginOpen}
          onOpenChange={setLoginOpen}
          apiBase={API_BASE}
          onLoggedIn={handleLoggedIn}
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
