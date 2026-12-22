"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createAgent } from "@ui-sdk/react/agent";
import { Preferences, usePreference } from "@ui-sdk/react/preferences";
import { Tabs } from "@ui-sdk/react/tabs";
import { LoginDialog } from "@/components/auth/login-dialog";
import { RegisterDialog } from "@/components/auth/register-dialog";
import { DevInspectorDrawer } from "@/components/dev/dev-inspector-drawer";
import {
  createId,
  formatApiError,
  sanitizeApiResult,
  streamSsePost,
} from "@/lib/api";
import { colorScheme } from "@/lib/theme";
import {
  API_BASE,
  isDevModeAllowed,
  type AgentInterrupt,
  type AgentToolStep,
  type ApiResult,
  type BackendConversation,
  type BackendMessage,
  type ChatCitation,
  type ChatMessage,
  type ContextBudget,
  type Conversation,
  type GenerativeUiWidget,
  type HealthSnapshot,
  type KnowledgeDocument,
  type PublicUser,
  type RecalledMemory,
  type RequestLogEntry,
  type RetrievedChunk,
  type ServiceTicket,
  type TicketScope,
  type TicketStatus,
  type TokenUsage,
  type TraceStep,
  type UsageSummary,
  type UserMemory,
  type ViewMode,
} from "@/lib/types";
import { ChatPanel } from "./chat-panel";
import { CommandPalette } from "./command-palette";
import { ContextDock } from "./context-dock";
import { KnowledgePanel } from "./knowledge-panel";
import { MemoryPanel } from "./memory-panel";
import { Sidebar } from "./sidebar";
import { TicketPanel } from "./ticket-panel";

function createInitialConversation(): Conversation {
  return {
    id: "conv-initial",
    title: "新对话",
    model: "gpt-4o-mini",
    updatedAt: new Date().toISOString(),
    messages: [],
    persisted: false,
    messagesLoaded: true,
    messageCount: 0,
  };
}

function mapBackendConversation(item: BackendConversation): Conversation {
  return {
    id: item.id,
    title: item.title,
    model: item.model ?? "gpt-4o-mini",
    updatedAt: item.updated_at,
    messages: [],
    persisted: true,
    messagesLoaded: false,
    messageCount: item.message_count,
  };
}

function mapBackendMessage(item: BackendMessage): ChatMessage {
  const meta = item.metadata_json ?? undefined;
  return {
    id: item.id,
    role: item.role === "tool" ? "assistant" : item.role,
    content: item.content,
    createdAt: item.created_at,
    ragEnabled: meta?.rag_enabled,
    provider: meta?.provider,
    model: meta?.model,
    usage: meta?.usage,
    citations: meta?.citations,
    memories: meta?.memories,
    toolSteps: meta?.tool_steps,
    contextBudget: meta?.context_budget,
    uiWidgets: meta?.ui_widgets,
    interrupt: meta?.interrupt,
    aborted: meta?.aborted,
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
  const [isStreaming, setIsStreaming] = useState(false);
  const [currentUser, setCurrentUser] = useState<PublicUser | null>(null);
  const documentUserRef = useRef<string | null>(null);
  documentUserRef.current = currentUser?.id ?? null;
  const [authChecking, setAuthChecking] = useState(true);
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [loadingConversationId, setLoadingConversationId] = useState<string | null>(null);
  const [usageSummary, setUsageSummary] = useState<UsageSummary | null>(null);
  const [usageLoading, setUsageLoading] = useState(false);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(false);
  const [memories, setMemories] = useState<UserMemory[]>([]);
  const [memoriesLoading, setMemoriesLoading] = useState(false);
  const [tickets, setTickets] = useState<ServiceTicket[]>([]);
  const [ticketsLoading, setTicketsLoading] = useState(false);
  const [ticketScope, setTicketScope] = useState<TicketScope>("mine");
  const [ticketPage, setTicketPage] = useState(1);
  const [ticketPageSize, setTicketPageSize] = useState(10);
  const [ticketTotal, setTicketTotal] = useState(0);
  const [ticketTotalPages, setTicketTotalPages] = useState(1);
  const [ticketStatusFilter, setTicketStatusFilter] = useState<string>("all");
  const [ticketCategoryFilter, setTicketCategoryFilter] = useState<string>("all");
  const [ticketSearchQuery, setTicketSearchQuery] = useState<string>("");
  const [ticketStatusCounts, setTicketStatusCounts] = useState<Record<string, number> | null>(null);
  const [pendingApprovalCount, setPendingApprovalCount] = useState(0);
  const [resumingRunId, setResumingRunId] = useState<string | null>(null);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const devModeAllowed = isDevModeAllowed();
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [dockOpen, setDockOpen] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [devMode, setDevMode] = useState(false);
  const effectiveDevMode = devModeAllowed && devMode;
  const [inviteCodeRequired, setInviteCodeRequired] = useState(false);
  const [documentAsyncUploadEnabled, setDocumentAsyncUploadEnabled] = useState(true);
  const [requestLogs, setRequestLogs] = useState<RequestLogEntry[]>([]);
  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthSnapshot>({
    checks: null,
    error: false,
    checking: true,
  });
  const abortControllerRef = useRef<AbortController | null>(null);
  const { value: themeValue } = usePreference(colorScheme);

  useEffect(() => {
    createAgent();
  }, []);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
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
      const result: ApiResult = sanitizeApiResult(await response.json());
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

  const loadConversationMessages = useCallback(
    async (conversationId: string, trailingSystemMessage?: ChatMessage) => {
      setLoadingConversationId(conversationId);
      try {
        const response = await fetch(
          `${API_BASE}/conversations/${conversationId}/messages`,
          {
            credentials: "include",
            cache: "no-store",
          }
        );
        if (!response.ok) return;
        const result: ApiResult = sanitizeApiResult(await response.json());
        if (!Array.isArray(result.messages)) return;
        const mapped = result.messages.map(mapBackendMessage);
        if (trailingSystemMessage) {
          mapped.push(trailingSystemMessage);
        }
        setConversations((prev) =>
          prev.map((conv) =>
            conv.id === conversationId
              ? {
                  ...conv,
                  title: result.conversation?.title ?? conv.title,
                  model: result.conversation?.model ?? conv.model,
                  messages: mapped,
                  messagesLoaded: true,
                  messageCount: mapped.length,
                }
              : conv
          )
        );
      } catch {
        // Ignore transient fetch errors while loading conversation history.
      } finally {
        setLoadingConversationId((prev) =>
          prev === conversationId ? null : prev
        );
      }
    },
    []
  );

  const loadConversations = useCallback(
    async (trailingSystemMessage?: ChatMessage) => {
      setConversationsLoading(true);
      try {
        const response = await fetch(`${API_BASE}/conversations`, {
          credentials: "include",
          cache: "no-store",
        });
        if (!response.ok) return;
        const result: ApiResult = sanitizeApiResult(await response.json());
        if (!Array.isArray(result.conversations) || result.conversations.length === 0) {
          return;
        }
        const mapped = result.conversations.map(mapBackendConversation);
        setConversations(mapped);
        const firstId = mapped[0].id;
        setActiveConversationId(firstId);
        void loadConversationMessages(firstId, trailingSystemMessage);
      } catch {
        // Ignore offline/initial probe errors.
      } finally {
        setConversationsLoading(false);
      }
    },
    [loadConversationMessages]
  );

  const loadDocuments = useCallback(async () => {
    const requestedUser = documentUserRef.current;
    setDocumentsLoading(true);
    try {
      const response = await fetch(`${API_BASE}/documents`, {
        credentials: "include",
        cache: "no-store",
      });
      if (!response.ok) return;
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (requestedUser === documentUserRef.current && Array.isArray(result.documents)) {
        setDocuments(result.documents);
      }
    } catch {
      // Ignore offline/initial probe errors.
    } finally {
      setDocumentsLoading(false);
    }
  }, []);

  const hasProcessingDocuments = documents.some((doc) => doc.status === "pending" || doc.status === "processing");
  useEffect(() => {
    if (currentUser?.id) void loadDocuments();
  }, [currentUser?.id, loadDocuments]);
  useEffect(() => {
    if (!currentUser || !hasProcessingDocuments) return;
    const interval = window.setInterval(() => void loadDocuments(), 3000);
    return () => window.clearInterval(interval);
  }, [currentUser, hasProcessingDocuments, loadDocuments]);

  const loadMemories = useCallback(async () => {
    setMemoriesLoading(true);
    try {
      const response = await fetch(`${API_BASE}/memories`, {
        credentials: "include",
        cache: "no-store",
      });
      if (!response.ok) return;
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (Array.isArray(result.memories)) {
        setMemories(result.memories);
      }
    } catch {
      // Ignore offline/initial probe errors.
    } finally {
      setMemoriesLoading(false);
    }
  }, []);

  const loadTickets = useCallback(
    async (options?: {
      scope?: TicketScope;
      page?: number;
      pageSize?: number;
      status?: string;
      category?: string;
      q?: string;
    }) => {
      const nextScope = options?.scope ?? "mine";
      const nextPage = options?.page ?? 1;
      const nextPageSize = options?.pageSize ?? 10;
      const nextStatus = options?.status ?? "all";
      const nextCategory = options?.category ?? "all";
      const nextQ = (options?.q ?? "").trim();

      setTicketsLoading(true);
      try {
        const params = new URLSearchParams();
        if (nextScope !== "mine") params.set("scope", nextScope);
        params.set("page", String(nextPage));
        params.set("page_size", String(nextPageSize));
        if (nextStatus !== "all") params.set("status", nextStatus);
        if (nextCategory !== "all") params.set("category", nextCategory);
        if (nextQ) params.set("q", nextQ);

        const query = params.toString();
        const url = query
          ? `${API_BASE}/tickets?${query}`
          : `${API_BASE}/tickets`;
        const response = await fetch(url, {
          credentials: "include",
          cache: "no-store",
        });
        if (!response.ok) return;
        const result: ApiResult = sanitizeApiResult(await response.json());
        if (Array.isArray(result.tickets)) {
          setTickets(result.tickets);
          setTicketPage(typeof result.page === "number" ? result.page : nextPage);
          setTicketPageSize(
            typeof result.page_size === "number" ? result.page_size : nextPageSize
          );
          setTicketTotal(
            typeof result.total === "number" ? result.total : result.tickets.length
          );
          setTicketTotalPages(
            typeof result.total_pages === "number" ? result.total_pages : 1
          );
        }
        if (result.status_counts && typeof result.status_counts === "object") {
          setTicketStatusCounts(result.status_counts);
        } else {
          setTicketStatusCounts(null);
        }
        if (typeof result.pending_approval_count === "number") {
          setPendingApprovalCount(result.pending_approval_count);
        }
      } catch {
        // Ignore offline/initial probe errors.
      } finally {
        setTicketsLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    if (devModeAllowed) {
      void checkHealth();
    }
  }, [checkHealth, devModeAllowed]);

  useEffect(() => {
    let cancelled = false;
    async function loadAuthConfig() {
      try {
        const response = await fetch(`${API_BASE}/auth/config`, {
          cache: "no-store",
        });
        if (!response.ok || cancelled) return;
        const data = await response.json();
        if (!cancelled && typeof data?.invite_code_required === "boolean") {
          setInviteCodeRequired(data.invite_code_required);
        }
        if (!cancelled && typeof data?.document_async_upload_enabled === "boolean") {
          setDocumentAsyncUploadEnabled(data.document_async_upload_enabled);
        }
      } catch {
        // Ignore offline/legacy backend probe errors.
      }
    }
    void loadAuthConfig();
    return () => {
      cancelled = true;
    };
  }, []);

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
          setConversationsLoading(true);
          setDocumentsLoading(true);
          setMemoriesLoading(true);
          setTicketsLoading(true);
          void fetchUsageSummary(false);
          void loadConversations();
          void loadDocuments();
          void loadMemories();
          const initialScope: TicketScope =
            data.user.role === "approver" || data.user.role === "admin"
              ? "all"
              : "mine";
          setTicketScope(initialScope);
          setTicketPage(1);
          setTicketStatusFilter("all");
          setTicketCategoryFilter("all");
          setTicketSearchQuery("");
          void loadTickets({ scope: initialScope, page: 1, pageSize: 10 });
        }
      } catch {
        // Ignore offline/initial unauthenticated probe errors.
      } finally {
        if (!cancelled) {
          setAuthChecking(false);
        }
      }
    }
    void restoreSession();
    return () => {
      cancelled = true;
    };
  }, [fetchUsageSummary, loadConversations, loadDocuments, loadMemories, loadTickets]);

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
        const nextMessages = [...conv.messages, ...additions];
        return {
          ...conv,
          title: nextTitle ?? conv.title,
          updatedAt: new Date().toISOString(),
          messages: nextMessages,
          messageCount: nextMessages.length,
        };
      })
    );
  }

  function handleRequestLogged(log: RequestLogEntry) {
    setRequestLogs((prev) => [log, ...prev]);
    setSelectedLogId(log.id);
  }

  async function createPersistedConversation(
    initialTitle?: string
  ): Promise<Conversation | null> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/conversations`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(initialTitle ? { title: initialTitle } : {}),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      const durationMs = Math.round(performance.now() - started);
      handleRequestLogged({
        id: createId("log"),
        method: "POST",
        path: "/conversations",
        status: response.status,
        durationMs,
        timestamp: new Date().toISOString(),
        requestSummary: { title: initialTitle ?? "新对话" },
        result,
      });
      if (response.ok && result.conversation) {
        return {
          ...mapBackendConversation(result.conversation),
          messagesLoaded: true,
        };
      }
    } catch {
      return null;
    }
    return null;
  }

  async function handleCreateConversation() {
    abortControllerRef.current?.abort();
    setIsStreaming(false);

    if (currentUser) {
      const created = await createPersistedConversation();
      if (created) {
        setConversations((prev) => [created, ...prev]);
        setActiveConversationId(created.id);
        setActiveView("chat");
        return;
      }
    }

    const nextConversation: Conversation = {
      id: createId("conv"),
      title: "新对话",
      model: "gpt-4o-mini",
      updatedAt: new Date().toISOString(),
      messages: [],
      persisted: false,
      messagesLoaded: true,
      messageCount: 0,
    };
    setConversations((prev) => [nextConversation, ...prev]);
    setActiveConversationId(nextConversation.id);
    setActiveView("chat");
  }

  function handleSelectConversation(conversationId: string) {
    setActiveConversationId(conversationId);
    setActiveView("chat");
    const target = conversations.find((item) => item.id === conversationId);
    if (target?.persisted && !target.messagesLoaded) {
      void loadConversationMessages(conversationId);
    }
  }

  async function handleDeleteConversation(conversationId: string) {
    if (conversationId === activeConversationId && isStreaming) {
      abortControllerRef.current?.abort();
      setIsStreaming(false);
    }

    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/conversations/${conversationId}`, {
        method: "DELETE",
        credentials: "include",
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "DELETE",
        path: `/conversations/${conversationId}`,
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { conversation_id: conversationId },
        result,
      });
      if (!response.ok) {
        appendMessages(conversationId, [
          {
            id: createId("msg"),
            role: "system",
            content: formatApiError(
              result,
              `删除会话失败（HTTP ${response.status}）`,
              response.headers.get("Retry-After")
            ),
            createdAt: new Date().toISOString(),
          },
        ]);
        return;
      }
    } catch {
      appendMessages(conversationId, [
        {
          id: createId("msg"),
          role: "system",
          content: "无法连接后端删除会话，请确认服务已启动后重试。",
          createdAt: new Date().toISOString(),
        },
      ]);
      return;
    }

    const remaining = conversations.filter((item) => item.id !== conversationId);
    if (remaining.length === 0) {
      const fresh = createInitialConversation();
      setConversations([fresh]);
      setActiveConversationId(fresh.id);
      setActiveView("chat");
      return;
    }

    setConversations(remaining);
    if (conversationId === activeConversationId) {
      const next = remaining[0];
      setActiveConversationId(next.id);
      if (next.persisted && !next.messagesLoaded) {
        void loadConversationMessages(next.id);
      }
    }
  }

  function handleStopStreaming() {
    abortControllerRef.current?.abort();
  }

  async function handleSendMessage(rawText: string) {
    const content = rawText.trim();
    if (!content || !activeConversation || isStreaming) return;

    setDraft("");
    setActiveView("chat");

    if (!currentUser) {
      const now = new Date().toISOString();
      appendMessages(activeConversation.id, [
        {
          id: createId("msg"),
          role: "user",
          content,
          createdAt: now,
        },
        {
          id: createId("msg"),
          role: "system",
          content:
            "请先登录或注册账号，再开始对话。",
          createdAt: now,
        },
      ]);
      return;
    }

    setIsStreaming(true);

    let targetConvId = activeConversation.id;
    let targetModel = activeConversation.model;
    if (!activeConversation.persisted) {
      const created = await createPersistedConversation();
      if (!created) {
        appendMessages(activeConversation.id, [
          {
            id: createId("msg"),
            role: "system",
            content: "创建服务端会话失败，请确认后端服务与数据库已就绪。",
            createdAt: new Date().toISOString(),
          },
        ]);
        setIsStreaming(false);
        return;
      }
      const preservedMessages = activeConversation.messages;
      targetConvId = created.id;
      targetModel = created.model;
      setConversations((prev) =>
        prev.map((conv) =>
          conv.id === activeConversation.id
            ? {
                ...created,
                messages: preservedMessages,
                messageCount: preservedMessages.length,
              }
            : conv
        )
      );
      setActiveConversationId(created.id);
    }

    const now = new Date().toISOString();
    const userMsgId = createId("msg");
    const assistantMsgId = createId("msg");
    const optimisticTitle =
      activeConversation.title === "新对话"
        ? content.slice(0, 24) + (content.length > 24 ? "…" : "")
        : undefined;

    appendMessages(
      targetConvId,
      [
        {
          id: userMsgId,
          role: "user",
          content,
          createdAt: now,
        },
        {
          id: assistantMsgId,
          role: "assistant",
          content: "",
          createdAt: now,
          ragEnabled,
          model: targetModel,
          streaming: true,
        },
      ],
      optimisticTitle
    );

    const controller = new AbortController();
    abortControllerRef.current = controller;

    const started = performance.now();
    let streamRequestId: string | undefined;
    let streamProvider: "openai-compatible" | "mock" | undefined;
    let streamModel = targetModel;
    let streamUsage: TokenUsage | undefined;
    let chunkCount = 0;
    let streamError: string | null = null;
    let aborted = false;
    let responseStatus = 200;

    const updateAssistantMessage = (
      updater: (msg: ChatMessage) => ChatMessage,
      nextTitle?: string
    ) => {
      setConversations((prev) =>
        prev.map((conv) => {
          if (conv.id !== targetConvId) return conv;
          return {
            ...conv,
            title: nextTitle ?? conv.title,
            updatedAt: new Date().toISOString(),
            messages: conv.messages.map((msg) =>
              msg.id === assistantMsgId ? updater(msg) : msg
            ),
          };
        })
      );
    };

    try {
      const outcome = await streamSsePost({
        url: `${API_BASE}/conversations/${targetConvId}/messages/stream`,
        body: { content, rag_enabled: ragEnabled },
        signal: controller.signal,
        onEvent: ({ event, data }) => {
          if (event === "meta") {
            if (typeof data.request_id === "string") {
              streamRequestId = data.request_id;
            }
            if (
              data.provider === "mock" ||
              data.provider === "openai-compatible"
            ) {
              streamProvider = data.provider;
            }
            if (typeof data.model === "string") {
              streamModel = data.model;
            }
            const nextTitle =
              typeof data.conversation_title === "string"
                ? data.conversation_title
                : undefined;
            const nextCitations = Array.isArray(data.citations)
              ? (data.citations as ChatCitation[])
              : undefined;
            const nextMemories = Array.isArray(data.memories)
              ? (data.memories as RecalledMemory[])
              : undefined;
            const nextBudget =
              data.context_budget && typeof data.context_budget === "object"
                ? (data.context_budget as ContextBudget)
                : undefined;
            updateAssistantMessage(
              (msg) => ({
                ...msg,
                provider: streamProvider ?? msg.provider,
                model: streamModel,
                citations: nextCitations ?? msg.citations,
                memories: nextMemories ?? msg.memories,
                contextBudget: nextBudget ?? msg.contextBudget,
              }),
              nextTitle
            );
          } else if (event === "tool_step") {
            const stepItem: AgentToolStep = {
              step: typeof data.step === "number" ? data.step : 1,
              tool_call_id: String(data.tool_call_id ?? ""),
              tool_name: String(data.tool_name ?? ""),
              status: String(data.status ?? "running"),
              summary: String(data.summary ?? ""),
              duration_ms:
                typeof data.duration_ms === "number" ? data.duration_ms : undefined,
            };
            const addedCitations = Array.isArray(data.citations)
              ? (data.citations as ChatCitation[])
              : undefined;
            updateAssistantMessage((msg) => {
              const existing = msg.toolSteps ?? [];
              const idx = existing.findIndex(
                (item) => item.tool_call_id === stepItem.tool_call_id
              );
              const nextSteps =
                idx >= 0
                  ? existing.map((item, i) => (i === idx ? stepItem : item))
                  : [...existing, stepItem];
              let nextCitations = msg.citations;
              if (addedCitations && addedCitations.length > 0) {
                const merged = [...(msg.citations ?? [])];
                const seen = new Set(merged.map((c) => c.chunk_id));
                for (const c of addedCitations) {
                  if (!seen.has(c.chunk_id)) {
                    seen.add(c.chunk_id);
                    merged.push(c);
                  }
                }
                nextCitations = merged;
              }
              return {
                ...msg,
                toolSteps: nextSteps,
                citations: nextCitations,
              };
            });
          } else if (event === "ui_patch") {
            const rawWidget =
              data.widget && typeof data.widget === "object"
                ? (data.widget as GenerativeUiWidget)
                : null;
            if (rawWidget && rawWidget.id) {
              const patchStatus =
                data.status === "streaming" ? "streaming" : "complete";
              const patchedWidget: GenerativeUiWidget = {
                ...rawWidget,
                _status: patchStatus,
              };
              updateAssistantMessage((msg) => {
                const existing = msg.uiWidgets ?? [];
                const idx = existing.findIndex((w) => w.id === patchedWidget.id);
                const nextWidgets =
                  idx >= 0
                    ? existing.map((w, i) => (i === idx ? patchedWidget : w))
                    : [...existing, patchedWidget];
                return { ...msg, uiWidgets: nextWidgets };
              });
            }
          } else if (event === "interrupt") {
            const interruptInfo: AgentInterrupt = {
              run_id: String(data.run_id ?? ""),
              status: String(data.status ?? "waiting_approval"),
              tool_name: String(data.tool_name ?? ""),
              tool_args:
                data.tool_args && typeof data.tool_args === "object"
                  ? (data.tool_args as Record<string, unknown>)
                  : {},
              reason: String(data.reason ?? ""),
            };
            const summaryText =
              typeof data.summary === "string"
                ? data.summary
                : "等待人工审批后继续执行。";
            updateAssistantMessage((msg) => ({
              ...msg,
              content: summaryText,
              interrupt: interruptInfo,
              streaming: false,
            }));
          } else if (event === "delta") {
            const deltaText =
              typeof data.content === "string" ? data.content : "";
            if (deltaText) {
              chunkCount += 1;
              updateAssistantMessage((msg) => ({
                ...msg,
                content: msg.content + deltaText,
              }));
            }
          } else if (event === "done") {
            if (typeof data.request_id === "string") {
              streamRequestId = data.request_id;
            }
            if (typeof data.chunk_count === "number") {
              chunkCount = data.chunk_count;
            }
            if (data.usage && typeof data.usage === "object") {
              streamUsage = data.usage as TokenUsage;
            }
          } else if (event === "error") {
            streamError =
              typeof data.detail === "string"
                ? data.detail
                : "流式生成过程中出现错误。";
            if (typeof data.request_id === "string") {
              streamRequestId = data.request_id;
            }
          }
        },
      });

      responseStatus = outcome.status;
      if (outcome.requestId && !streamRequestId) {
        streamRequestId = outcome.requestId;
      }

      if (!outcome.ok) {
        streamError = formatApiError(
          outcome.errorResult ?? {},
          `请求失败（HTTP ${outcome.status}）`,
          outcome.retryAfter
        );
        if (outcome.status === 401) {
          setCurrentUser(null);
          setUsageSummary(null);
        }
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        aborted = true;
      } else {
        responseStatus = 0;
        streamError = "无法连接到流式对话服务，请检查后端是否已启动。";
      }
    } finally {
      const durationMs = Math.round(performance.now() - started);
      const logId = createId("log");
      const traceSteps: TraceStep[] = [
        {
          event: "chat.stream.started",
          elapsed_ms: 1,
          statement: `model=${streamModel} provider=${streamProvider ?? "unknown"}`,
        },
      ];
      if (aborted) {
        traceSteps.push({
          event: "chat.stream.aborted",
          elapsed_ms: durationMs,
          statement: `chunks=${chunkCount}`,
        });
      } else if (streamError) {
        traceSteps.push({
          event: "chat.stream.error",
          elapsed_ms: durationMs,
          statement: streamError,
        });
      } else {
        traceSteps.push({
          event: "chat.stream.completed",
          elapsed_ms: durationMs,
          statement: `chunks=${chunkCount} total_tokens=${streamUsage?.total_tokens ?? 0}`,
        });
      }

      handleRequestLogged({
        id: logId,
        method: "POST",
        path: `/conversations/${targetConvId}/messages/stream`,
        status: responseStatus,
        durationMs,
        timestamp: new Date().toISOString(),
        requestSummary: {
          rag_enabled: ragEnabled,
          prompt_length: content.length,
        },
        result: {
          request_id: streamRequestId,
          provider: streamProvider,
          model: streamModel,
          chunk_count: chunkCount,
          usage: streamUsage,
          detail: streamError ?? undefined,
          trace: traceSteps,
        },
      });

      updateAssistantMessage((msg) => ({
        ...msg,
        content: streamError
          ? msg.content
            ? `${msg.content}\n\n[错误] ${streamError}`
            : `[错误] ${streamError}`
          : msg.content || (aborted ? "（已手动停止生成）" : ""),
        streaming: false,
        aborted,
        usage: streamUsage,
        requestLogId: logId,
      }));

      abortControllerRef.current = null;
      setIsStreaming(false);
      if (!streamError || aborted) {
        void fetchUsageSummary(false);
      }
    }
  }

  function recordAuthEvent(
    user: PublicUser,
    log: RequestLogEntry,
    content: string
  ) {
    setCurrentUser(user);
    handleRequestLogged(log);
    const systemMsg: ChatMessage = {
      id: createId("msg"),
      role: "system",
      content,
      createdAt: new Date().toISOString(),
      requestLogId: log.id,
    };
    if (activeConversation) {
      appendMessages(activeConversation.id, [systemMsg]);
    }
    setActiveView("chat");
    void fetchUsageSummary(false);
    void loadConversations(systemMsg);
    void loadDocuments();
    void loadMemories();
    const initialScope: TicketScope =
      user.role === "approver" || user.role === "admin" ? "all" : "mine";
    setTicketScope(initialScope);
    setTicketPage(1);
    setTicketStatusFilter("all");
    setTicketCategoryFilter("all");
    setTicketSearchQuery("");
    void loadTickets({ scope: initialScope, page: 1, pageSize: 10 });
  }

  async function handleSeedSamples(): Promise<{
    createdCount: number;
    skippedCount: number;
    error?: string;
  }> {
    try {
      const response = await fetch(`${API_BASE}/documents/seed-samples`, {
        method: "POST",
        credentials: "include",
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (!response.ok) {
        return {
          createdCount: 0,
          skippedCount: 0,
          error: formatApiError(result, "导入企业制度样板失败。"),
        };
      }
      if (Array.isArray(result.documents) && result.documents.length > 0) {
        setDocuments((prev) => [...result.documents!, ...prev]);
      }
      return {
        createdCount: result.created_count ?? 0,
        skippedCount: result.skipped_count ?? 0,
      };
    } catch {
      return {
        createdCount: 0,
        skippedCount: 0,
        error: "无法连接服务器导入样板文档，请稍后重试。",
      };
    }
  }

  async function handleCreateTicket(payload: {
    category: "it_support" | "hr_service" | "admin_request";
    priority: "low" | "normal" | "high" | "urgent";
    title: string;
    description: string;
  }): Promise<string | null> {
    try {
      const response = await fetch(`${API_BASE}/tickets`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (!response.ok || !result.ticket) {
        return formatApiError(result, "提交工单失败，请稍后重试。");
      }
      setTicketPage(1);
      setTicketStatusFilter("all");
      await loadTickets({
        scope: ticketScope,
        page: 1,
        pageSize: ticketPageSize,
        status: "all",
        category: ticketCategoryFilter,
        q: ticketSearchQuery,
      });
      return null;
    } catch {
      return "无法连接服务器提交工单，请稍后重试。";
    }
  }

  async function handleQueryTickets(patch: {
    scope?: TicketScope;
    page?: number;
    pageSize?: number;
    status?: string;
    category?: string;
    q?: string;
  }) {
    const nextScope = patch.scope ?? ticketScope;
    const nextPage = patch.page ?? ticketPage;
    const nextPageSize = patch.pageSize ?? ticketPageSize;
    const nextStatus = patch.status ?? ticketStatusFilter;
    const nextCategory = patch.category ?? ticketCategoryFilter;
    const nextQ = patch.q ?? ticketSearchQuery;

    setTicketScope(nextScope);
    setTicketPage(nextPage);
    setTicketPageSize(nextPageSize);
    setTicketStatusFilter(nextStatus);
    setTicketCategoryFilter(nextCategory);
    setTicketSearchQuery(nextQ);

    await loadTickets({
      scope: nextScope,
      page: nextPage,
      pageSize: nextPageSize,
      status: nextStatus,
      category: nextCategory,
      q: nextQ,
    });
  }

  async function handleReviewTicket(
    ticketId: string,
    decision: "approved" | "rejected",
    comment?: string
  ): Promise<string | null> {
    try {
      const response = await fetch(`${API_BASE}/tickets/${ticketId}/review`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          decision,
          comment: comment?.trim() || undefined,
        }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (!response.ok || !result.ticket) {
        return formatApiError(result, "工单审批失败，请稍后重试。");
      }
      await loadTickets({
        scope: ticketScope,
        page: ticketPage,
        pageSize: ticketPageSize,
        status: ticketStatusFilter,
        category: ticketCategoryFilter,
        q: ticketSearchQuery,
      });
      return null;
    } catch {
      return "无法连接服务器执行审批，请稍后重试。";
    }
  }

  async function handleUpdateTicketStatus(
    ticketId: string,
    status: TicketStatus,
    note?: string
  ): Promise<string | null> {
    try {
      const response = await fetch(`${API_BASE}/tickets/${ticketId}`, {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, note: note?.trim() || undefined }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      if (!response.ok || !result.ticket) {
        return formatApiError(result, "更新工单状态失败，请稍后重试。");
      }
      await loadTickets({
        scope: ticketScope,
        page: ticketPage,
        pageSize: ticketPageSize,
        status: ticketStatusFilter,
        category: ticketCategoryFilter,
        q: ticketSearchQuery,
      });
      return null;
    } catch {
      return "无法连接服务器更新工单状态，请稍后重试。";
    }
  }

  async function handleCreateMemory(content: string): Promise<string | null> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/memories`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, category: "preference" }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "POST",
        path: "/memories",
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { category: "preference", length: content.length },
        result,
      });
      if (!response.ok || !result.memory) {
        return formatApiError(
          result,
          `保存记忆失败（HTTP ${response.status}）`,
          response.headers.get("Retry-After")
        );
      }
      setMemories((prev) => [result.memory!, ...prev]);
      return null;
    } catch {
      return "无法连接长期记忆接口，请确认后端已启动。";
    }
  }

  async function handleDeleteMemory(memoryId: string): Promise<string | null> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/memories/${memoryId}`, {
        method: "DELETE",
        credentials: "include",
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "DELETE",
        path: `/memories/${memoryId}`,
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { memory_id: memoryId },
        result,
      });
      if (response.ok) {
        setMemories((prev) => prev.filter((item) => item.id !== memoryId));
        return null;
      }
      return formatApiError(
        result,
        `删除记忆失败（HTTP ${response.status}）`,
        response.headers.get("Retry-After")
      );
    } catch {
      return "无法连接后端删除记忆，请稍后重试。";
    }
  }

  async function handleResumeAgentRun(
    runId: string,
    decision: "approved" | "rejected"
  ): Promise<void> {
    setResumingRunId(runId);
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/agent/runs/${runId}/resume`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      const logId = createId("log");
      handleRequestLogged({
        id: logId,
        method: "POST",
        path: `/agent/runs/${runId}/resume`,
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { run_id: runId, decision },
        result,
      });
      if (!response.ok || !result.run) {
        const detail = formatApiError(
          result,
          `审批失败（HTTP ${response.status}）`,
          response.headers.get("Retry-After")
        );
        const targetConv = conversations.find((conv) =>
          conv.messages.some((m) => m.interrupt?.run_id === runId)
        );
        const targetId = targetConv?.id ?? activeConversation?.id;
        if (targetId) {
          appendMessages(targetId, [
            {
              id: createId("msg"),
              role: "system",
              content: detail,
              createdAt: new Date().toISOString(),
            },
          ]);
        }
        return;
      }

      const updatedStatus = result.run.status;
      setConversations((prev) =>
        prev.map((conv) => {
          const hasRun = conv.messages.some(
            (m) => m.interrupt?.run_id === runId
          );
          if (!hasRun) return conv;
          const nextMessages = conv.messages.map((m) =>
            m.interrupt?.run_id === runId
              ? {
                  ...m,
                  interrupt: {
                    ...m.interrupt,
                    status: updatedStatus,
                    decision,
                  },
                }
              : m
          );
          if (result.message) {
            nextMessages.push({
              ...mapBackendMessage(result.message),
              requestLogId: logId,
            });
          }
          return {
            ...conv,
            updatedAt: new Date().toISOString(),
            messages: nextMessages,
            messageCount: nextMessages.length,
          };
        })
      );

      if (result.created_memory) {
        setMemories((prev) => [result.created_memory!, ...prev]);
      }
      if (result.created_document) {
        setDocuments((prev) => [result.created_document!, ...prev]);
      }
      if (result.created_ticket) {
        setTicketPage(1);
        setTicketStatusFilter("all");
        void loadTickets({
          scope: ticketScope,
          page: 1,
          pageSize: ticketPageSize,
          status: "all",
          category: ticketCategoryFilter,
          q: ticketSearchQuery,
        });
      }
    } catch {
      const targetConv = conversations.find((conv) =>
        conv.messages.some((m) => m.interrupt?.run_id === runId)
      );
      const targetId = targetConv?.id ?? activeConversation?.id;
      if (targetId) {
        appendMessages(targetId, [
          {
            id: createId("msg"),
            role: "system",
            content: "无法连接后端提交审批，请确认服务已启动后重试。",
            createdAt: new Date().toISOString(),
          },
        ]);
      }
    } finally {
      setResumingRunId(null);
    }
  }

  async function handleUploadDocument(payload: {
    filename: string;
    content: string;
    contentType: string;
  }): Promise<string | null> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/documents`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: payload.filename,
          content: payload.content,
          content_type: payload.contentType,
        }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "POST",
        path: "/documents",
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: {
          filename: payload.filename,
          bytes: payload.content.length,
        },
        result,
      });
      if (!response.ok || !result.document) {
        return formatApiError(
          result,
          `上传失败（HTTP ${response.status}）`,
          response.headers.get("Retry-After")
        );
      }
      setDocuments((prev) => [result.document!, ...prev]);
      return null;
    } catch {
      return "无法连接后端知识库接口，请确认服务已启动。";
    }
  }

  async function handleUploadFile(file: File): Promise<string | null> {
    const requestedUser = documentUserRef.current;
    const started = performance.now();
    const body = new FormData();
    body.append("file", file);
    try {
      const response = await fetch(`${API_BASE}/documents/upload`, {
        method: "POST", credentials: "include", body,
      });
      const result: ApiResult = await response.json().catch(() => ({ detail: `上传失败（HTTP ${response.status}）` }));
      if (requestedUser !== documentUserRef.current) return "账号已切换，请重新上传。";
      handleRequestLogged({ id: createId("log"), method: "POST", path: "/documents/upload",
        status: response.status, durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(), requestSummary: { filename: file.name, bytes: file.size }, result });
      if (!response.ok || !result.document) return formatApiError(result, "文件上传失败。", response.headers.get("Retry-After"));
      setDocuments((prev) => [result.document!, ...prev]);
      return null;
    } catch {
      return "无法上传文件，请确认后端服务已启动。";
    }
  }

  async function handleRetryDocument(documentId: string): Promise<string | null> {
    const requestedUser = documentUserRef.current;
    try {
      const response = await fetch(`${API_BASE}/documents/${documentId}/retry`, { method: "POST", credentials: "include" });
      const result: ApiResult = await response.json();
      if (requestedUser !== documentUserRef.current) return "账号已切换。";
      if (!response.ok || !result.document) return formatApiError(result, "重试失败。", response.headers.get("Retry-After"));
      setDocuments((prev) => prev.map((doc) => doc.id === documentId ? result.document! : doc));
      return null;
    } catch {
      return "无法连接服务，请稍后重试。";
    }
  }

  async function handleDeleteDocument(documentId: string): Promise<string | null> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/documents/${documentId}`, {
        method: "DELETE",
        credentials: "include",
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "DELETE",
        path: `/documents/${documentId}`,
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { document_id: documentId },
        result,
      });
      if (response.ok) {
        setDocuments((prev) => prev.filter((item) => item.id !== documentId));
        return null;
      }
      return formatApiError(
        result,
        `删除文档失败（HTTP ${response.status}）`,
        response.headers.get("Retry-After")
      );
    } catch {
      return "无法连接后端删除文档，请稍后重试。";
    }
  }

  async function handleSearchDocuments(
    query: string
  ): Promise<{ results: RetrievedChunk[]; provider: string; error?: string }> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/documents/search`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, top_k: 3 }),
      });
      const result: ApiResult = sanitizeApiResult(await response.json());
      handleRequestLogged({
        id: createId("log"),
        method: "POST",
        path: "/documents/search",
        status: response.status,
        durationMs: Math.round(performance.now() - started),
        timestamp: new Date().toISOString(),
        requestSummary: { query, top_k: 3 },
        result,
      });
      if (!response.ok) {
        return {
          results: [],
          provider: "",
          error: formatApiError(
            result,
            `检索失败（HTTP ${response.status}）`,
            response.headers.get("Retry-After")
          ),
        };
      }
      return {
        results: result.results ?? [],
        provider: result.embedding_provider ?? "local-hash",
      };
    } catch {
      return {
        results: [],
        provider: "",
        error: "无法连接向量检索服务，请检查后端状态。",
      };
    }
  }

  function handleRegistered(user: PublicUser, log: RequestLogEntry) {
    const display = user.display_name || user.email;
    recordAuthEvent(
      user,
      log,
      `欢迎，${display}（${user.email}）！账号已创建并自动登录。`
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
    abortControllerRef.current?.abort();
    setIsStreaming(false);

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
      const fresh = createInitialConversation();
      fresh.messages = [
        {
          id: createId("msg"),
          role: "system",
          content: "已退出当前账号。",
          createdAt: new Date().toISOString(),
          requestLogId: logEntry.id,
        },
      ];
      fresh.messageCount = 1;
      setConversations([fresh]);
      setActiveConversationId(fresh.id);
    } finally {
      setCurrentUser(null);
      setUsageSummary(null);
      setDocuments([]);
      setMemories([]);
      setTickets([]);
      setTicketScope("mine");
      setTicketPage(1);
      setTicketPageSize(10);
      setTicketTotal(0);
      setTicketTotalPages(1);
      setTicketStatusFilter("all");
      setTicketCategoryFilter("all");
      setTicketSearchQuery("");
      setTicketStatusCounts(null);
      setPendingApprovalCount(0);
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
          className={`workspace-tabs ${
            sidebarOpen ? "has-sidebar" : "is-sidebar-collapsed"
          } ${
            activeView === "chat" && dockOpen ? "has-dock" : "no-dock"
          }`}
          value={activeView}
          onValueChange={(value) => {
            if (
              value === "chat" ||
              value === "knowledge" ||
              value === "tickets" ||
              value === "memory"
            ) {
              setActiveView(value);
            }
          }}
        >
          <Sidebar
            activeView={activeView}
            sidebarOpen={sidebarOpen}
            conversations={conversations}
            activeConversationId={activeConversation?.id ?? ""}
            currentUser={currentUser}
            authChecking={authChecking}
            conversationsLoading={conversationsLoading}
            usageSummary={usageSummary}
            usageLoading={usageLoading}
            themeValue={themeValue}
            devMode={effectiveDevMode}
            devModeAllowed={devModeAllowed}
            health={health}
            logCount={requestLogs.length}
            memoryCount={memories.length}
            ticketCount={
              currentUser?.role === "approver" || currentUser?.role === "admin"
                ? pendingApprovalCount
                : tickets.filter(
                    (t) =>
                      t.status === "pending_approval" ||
                      t.status === "open" ||
                      t.status === "in_progress"
                  ).length
            }
            onToggleSidebar={() => setSidebarOpen((prev) => !prev)}
            onOpenCommandPalette={() => setPaletteOpen(true)}
            onCreateConversation={() => void handleCreateConversation()}
            onSelectConversation={handleSelectConversation}
            onDeleteConversation={(id) => void handleDeleteConversation(id)}
            onOpenLogin={() => setLoginOpen(true)}
            onOpenRegister={() => setRegisterOpen(true)}
            onLogout={() => void handleLogout()}
            onRefreshUsage={() => void fetchUsageSummary(true)}
            onDevModeChange={(enabled) => {
              if (devModeAllowed) setDevMode(enabled);
            }}
            onOpenInspector={() => {
              if (devModeAllowed) openInspectorForLog();
            }}
          />

          <main className="main-stage">
            <ChatPanel
              conversation={activeConversation}
              currentUser={currentUser}
              authChecking={authChecking}
              messagesLoading={
                conversationsLoading ||
                (Boolean(activeConversation?.id) &&
                  loadingConversationId === activeConversation?.id) ||
                Boolean(
                  activeConversation?.persisted &&
                    !activeConversation.messagesLoaded
                )
              }
              ragEnabled={ragEnabled}
              devMode={effectiveDevMode}
              draft={draft}
              isStreaming={isStreaming}
              resumingRunId={resumingRunId}
              dockOpen={dockOpen}
              onToggleDock={() => setDockOpen((prev) => !prev)}
              onOpenCommandPalette={() => setPaletteOpen(true)}
              onRagChange={setRagEnabled}
              onDraftChange={setDraft}
              onSendMessage={(text) => void handleSendMessage(text)}
              onStopStreaming={handleStopStreaming}
              onResumeAgentRun={(runId, decision) =>
                void handleResumeAgentRun(runId, decision)
              }
              onOpenLogin={() => setLoginOpen(true)}
              onOpenRegister={() => setRegisterOpen(true)}
              onOpenInspectorForLog={(logId) => {
                if (devModeAllowed) openInspectorForLog(logId);
              }}
            />

            <KnowledgePanel
              key={`knowledge-${currentUser?.id ?? "guest"}`}
              currentUser={currentUser}
              authChecking={authChecking}
              documents={documents}
              loading={documentsLoading}
              devMode={effectiveDevMode}
              documentAsyncUploadEnabled={documentAsyncUploadEnabled}
              onBackToChat={() => setActiveView("chat")}
              onOpenLogin={() => setLoginOpen(true)}
              onOpenRegister={() => setRegisterOpen(true)}
              onUploadDocument={handleUploadDocument}
              onUploadFile={handleUploadFile}
              onRetryDocument={handleRetryDocument}
              onSeedSamples={handleSeedSamples}
              onDeleteDocument={handleDeleteDocument}
              onSearchDocuments={handleSearchDocuments}
            />

            <TicketPanel
              key={`tickets-${currentUser?.id ?? "guest"}`}
              currentUser={currentUser}
              authChecking={authChecking}
              tickets={tickets}
              scope={ticketScope}
              page={ticketPage}
              pageSize={ticketPageSize}
              total={ticketTotal}
              totalPages={ticketTotalPages}
              statusFilter={ticketStatusFilter}
              categoryFilter={ticketCategoryFilter}
              searchQuery={ticketSearchQuery}
              statusCounts={ticketStatusCounts}
              pendingApprovalCount={pendingApprovalCount}
              loading={ticketsLoading}
              onBackToChat={() => setActiveView("chat")}
              onOpenLogin={() => setLoginOpen(true)}
              onOpenRegister={() => setRegisterOpen(true)}
              onQueryChange={(patch) => void handleQueryTickets(patch)}
              onRefreshTickets={() =>
                void loadTickets({
                  scope: ticketScope,
                  page: ticketPage,
                  pageSize: ticketPageSize,
                  status: ticketStatusFilter,
                  category: ticketCategoryFilter,
                  q: ticketSearchQuery,
                })
              }
              onCreateTicket={handleCreateTicket}
              onReviewTicket={handleReviewTicket}
              onUpdateTicketStatus={handleUpdateTicketStatus}
            />

            <MemoryPanel
              key={`memory-${currentUser?.id ?? "guest"}`}
              currentUser={currentUser}
              authChecking={authChecking}
              memories={memories}
              loading={memoriesLoading}
              onBackToChat={() => setActiveView("chat")}
              onOpenLogin={() => setLoginOpen(true)}
              onOpenRegister={() => setRegisterOpen(true)}
              onCreateMemory={handleCreateMemory}
              onDeleteMemory={handleDeleteMemory}
            />
          </main>

          {activeView === "chat" && (
            <ContextDock
              open={dockOpen}
              currentUser={currentUser}
              messages={activeConversation?.messages ?? []}
              tickets={tickets}
              pendingApprovalCount={pendingApprovalCount}
              ragEnabled={ragEnabled}
              isStreaming={isStreaming}
              devMode={effectiveDevMode}
              onClose={() => setDockOpen(false)}
              onNavigateView={(view) => setActiveView(view)}
              onQuickPrompt={(prompt) => {
                setActiveView("chat");
                void handleSendMessage(prompt);
              }}
            />
          )}
        </Tabs>

        <CommandPalette
          open={paletteOpen}
          onOpenChange={setPaletteOpen}
          conversations={conversations}
          dockOpen={dockOpen}
          sidebarOpen={sidebarOpen}
          onCreateConversation={() => void handleCreateConversation()}
          onSelectConversation={handleSelectConversation}
          onNavigateView={(view) => setActiveView(view)}
          onToggleDock={() => setDockOpen((prev) => !prev)}
          onToggleSidebar={() => setSidebarOpen((prev) => !prev)}
        />

        <RegisterDialog
          open={registerOpen}
          onOpenChange={setRegisterOpen}
          apiBase={API_BASE}
          inviteCodeRequired={inviteCodeRequired}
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

        {devModeAllowed && (
          <DevInspectorDrawer
            open={inspectorOpen}
            onOpenChange={setInspectorOpen}
            health={health}
            onRefreshHealth={() => void checkHealth()}
            logs={requestLogs}
            selectedLogId={selectedLogId}
            onSelectLog={setSelectedLogId}
          />
        )}
      </div>
    </Preferences>
  );
}
