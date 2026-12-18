"use client";

import {
  useEffect,
  useMemo,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { Button } from "@ui-sdk/react/button";
import {
  createScrollAreaController,
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import { Switch, SwitchThumb } from "@ui-sdk/react/switch";
import { TabsPanel } from "@ui-sdk/react/tabs";
import { Textarea } from "@ui-sdk/react/textarea";
import type { AgentInterrupt, Conversation, PublicUser } from "@/lib/types";
import { API_BASE } from "@/lib/types";
import { MessageMarkdown } from "./message-markdown";

type SuggestedPrompt = {
  prompt: string;
  enableRag?: boolean;
};

const SUGGESTED_PROMPTS: SuggestedPrompt[] = [
  {
    prompt: "记住：我偏好先给结论，再用要点和表格简洁回答",
  },
  {
    prompt: "结合我上传的知识库文档，总结其中的核心规则和注意事项",
    enableRag: true,
  },
  {
    prompt: "用三点总结 Next.js + FastAPI + pgvector 构建 AI 全栈应用的关键架构取舍",
  },
];

type ChatPanelProps = {
  conversation: Conversation | undefined;
  currentUser: PublicUser | null;
  authChecking?: boolean;
  messagesLoading?: boolean;
  ragEnabled: boolean;
  devMode: boolean;
  draft: string;
  isStreaming: boolean;
  resumingRunId: string | null;
  onRagChange: (enabled: boolean) => void;
  onDraftChange: (value: string) => void;
  onSendMessage: (text: string) => void;
  onStopStreaming: () => void;
  onResumeAgentRun: (runId: string, decision: "approved" | "rejected") => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onOpenInspectorForLog: (logId: string) => void;
};

function getInterruptTitle(interrupt: AgentInterrupt, devMode: boolean): string {
  if (devMode) {
    if (interrupt.status === "waiting_approval") return "人工审批挂起 (HITL)";
    if (interrupt.status === "completed") return "已批准并恢复执行";
    return "已拒绝执行";
  }

  if (interrupt.status === "completed") {
    return interrupt.tool_name === "save_knowledge_note"
      ? "已保存到知识库"
      : "已保存为个人记忆";
  }
  if (interrupt.status === "rejected") {
    return "已取消保存";
  }
  return interrupt.tool_name === "save_knowledge_note"
    ? "确认保存到知识库？"
    : "确认保存这条个人记忆？";
}

function getInterruptDescription(
  interrupt: AgentInterrupt,
  devMode: boolean
): string {
  if (devMode) {
    return interrupt.reason;
  }
  if (interrupt.tool_name === "save_knowledge_note") {
    return "保存后可在后续对话中通过知识库检索引用。";
  }
  return "保存后，AI 会在之后的新对话中记住你的这条偏好或背景。";
}

export function ChatPanel({
  conversation,
  currentUser,
  authChecking = false,
  messagesLoading = false,
  ragEnabled,
  devMode,
  draft,
  isStreaming,
  resumingRunId,
  onRagChange,
  onDraftChange,
  onSendMessage,
  onStopStreaming,
  onResumeAgentRun,
  onOpenLogin,
  onOpenInspectorForLog,
}: ChatPanelProps) {
  const chatScrollController = useMemo(() => createScrollAreaController(), []);

  // Switching conversations (or loading history) should land at the newest message.
  useEffect(() => {
    chatScrollController.scrollToEnd({ behavior: "instant" });
  }, [conversation?.id, chatScrollController]);

  function handleComposerSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isStreaming) return;
    onSendMessage(draft);
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      if (!isStreaming) {
        onSendMessage(draft);
      }
    }
  }

  return (
    <TabsPanel className="stage-panel" value="chat">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>{conversation?.title ?? "新对话"}</h1>
          {devMode && (
            <span className="model-chip">
              {conversation?.model ?? "gpt-4o-mini"}
            </span>
          )}
        </div>
        <div className="stage-actions">
          <label className="rag-switch">
            <span>知识库检索</span>
            <Switch
              checked={ragEnabled}
              onCheckedChange={(checked) => onRagChange(checked)}
            >
              <SwitchThumb className="switch-thumb" />
            </Switch>
          </label>
          {authChecking ? (
            <span
              className="skeleton-pill"
              style={{ width: 68 }}
              aria-hidden="true"
            />
          ) : currentUser ? (
            <span className="user-pill" title={currentUser.email}>
              {currentUser.display_name || currentUser.email}
            </span>
          ) : (
            <Button
              className="ghost-sm-btn header-login-btn"
              onClick={onOpenLogin}
            >
              登录
            </Button>
          )}
        </div>
      </header>

      <ScrollArea
        className="chat-scroll"
        stickToEnd
        controller={chatScrollController}
      >
        <ScrollAreaViewport className="chat-viewport">
          <ScrollAreaContent className="chat-content">
            {authChecking || messagesLoading ? (
              <div
                className="chat-loading-skeleton"
                role="status"
                aria-label="正在加载对话内容"
              >
                <div className="chat-skeleton-turn">
                  <div className="chat-skeleton-user">
                    <span className="skeleton-line" style={{ width: "82%" }} />
                    <span className="skeleton-line" style={{ width: "54%" }} />
                  </div>
                  <div className="chat-skeleton-assistant">
                    <span className="skeleton-line is-sm" style={{ width: 56 }} />
                    <span className="skeleton-line" style={{ width: "92%" }} />
                    <span className="skeleton-line" style={{ width: "86%" }} />
                    <span className="skeleton-line" style={{ width: "68%" }} />
                    <div className="chat-skeleton-footer">
                      <span className="skeleton-pill" style={{ width: 120 }} />
                      <span className="skeleton-pill" style={{ width: 148 }} />
                    </div>
                  </div>
                </div>
                <div className="chat-skeleton-turn">
                  <div className="chat-skeleton-user" style={{ width: "min(240px, 55%)" }}>
                    <span className="skeleton-line" style={{ width: "76%" }} />
                  </div>
                  <div className="chat-skeleton-assistant">
                    <span className="skeleton-line is-sm" style={{ width: 56 }} />
                    <span className="skeleton-line" style={{ width: "88%" }} />
                    <span className="skeleton-line" style={{ width: "62%" }} />
                  </div>
                </div>
              </div>
            ) : !conversation || conversation.messages.length === 0 ? (
              <div className="chat-empty">
                <div className="chat-empty-badge">AI Workspace</div>
                <h2>你好，今天想处理什么？</h2>
                <p>
                  结合你的个人知识库与长期偏好，随时发起提问、整理文档或沉淀常用信息。
                </p>
                <div className="prompt-grid" role="group" aria-label="快捷提问">
                  {SUGGESTED_PROMPTS.map((item) => (
                    <Button
                      key={item.prompt}
                      className="prompt-card"
                      onClick={() => {
                        if (item.enableRag && !ragEnabled) {
                          onRagChange(true);
                        }
                        onSendMessage(item.prompt);
                      }}
                    >
                      <span>{item.prompt}</span>
                      <span aria-hidden="true">↗</span>
                    </Button>
                  ))}
                </div>
              </div>
            ) : (
              <ol className="message-list" aria-label="对话消息记录">
                {conversation.messages.map((message) => (
                  <li
                    key={message.id}
                    className={`message-item is-${message.role}`}
                  >
                    {message.role === "system" ? (
                      <div className="system-event-card" role="status">
                        <span className="system-event-text">
                          {message.content}
                        </span>
                        {devMode && message.requestLogId && (
                          <Button
                            className="inline-link-btn"
                            onClick={() =>
                              onOpenInspectorForLog(message.requestLogId!)
                            }
                          >
                            查看请求链路
                          </Button>
                        )}
                      </div>
                    ) : (
                      <article
                        className="message-bubble"
                        aria-label={
                          message.role === "user"
                            ? currentUser?.display_name || "你"
                            : "AI 助手"
                        }
                      >
                        {message.role === "assistant" && (
                          <header className="message-meta">
                            <span>AI 助手</span>
                            {message.streaming && (
                              <span className="streaming-tag">生成中…</span>
                            )}
                            {message.aborted && (
                              <span className="aborted-tag">已停止</span>
                            )}
                            {devMode && message.provider === "mock" && (
                              <span className="provider-tag">模拟流</span>
                            )}
                            {devMode &&
                              typeof message.ragEnabled === "boolean" && (
                                <span className="rag-tag">
                                  {message.ragEnabled ? "RAG 已启用" : "纯模型"}
                                </span>
                              )}
                            {devMode &&
                              message.memories &&
                              message.memories.length > 0 && (
                                <span className="memory-tag">
                                  已召回 {message.memories.length} 条长期记忆
                                </span>
                              )}
                            {devMode &&
                              message.usage &&
                              message.usage.total_tokens > 0 && (
                                <span className="usage-tag">
                                  {message.usage.total_tokens} tokens
                                </span>
                              )}
                            {devMode && message.requestLogId && (
                              <Button
                                className="inline-link-btn"
                                onClick={() =>
                                  onOpenInspectorForLog(message.requestLogId!)
                                }
                              >
                                查看请求链路
                              </Button>
                            )}
                          </header>
                        )}
                        {message.role === "assistant" ? (
                          <MessageMarkdown
                            content={message.content ||
                              (message.streaming ? "正在思考并生成回复…" : "")}
                          />
                        ) : (
                          <p>{message.content}</p>
                        )}
                        {message.role === "assistant" && message.interrupt && (
                          <div
                            className="hitl-card"
                            role="region"
                            aria-label="操作确认"
                          >
                            <div className="hitl-header">
                              <span className="hitl-badge">
                                {getInterruptTitle(message.interrupt, devMode)}
                              </span>
                              {devMode && (
                                <code className="hitl-tool">
                                  {message.interrupt.tool_name}
                                </code>
                              )}
                            </div>
                            <p className="hitl-reason">
                              {getInterruptDescription(
                                message.interrupt,
                                devMode
                              )}
                            </p>
                            {message.interrupt.status ===
                              "waiting_approval" && (
                              <div className="hitl-actions">
                                <Button
                                  className="primary-sm-btn"
                                  disabled={
                                    resumingRunId === message.interrupt.run_id
                                  }
                                  onClick={() =>
                                    onResumeAgentRun(
                                      message.interrupt!.run_id,
                                      "approved"
                                    )
                                  }
                                >
                                  {resumingRunId === message.interrupt.run_id
                                    ? "处理中…"
                                    : devMode
                                      ? "批准执行"
                                      : "确认保存"}
                                </Button>
                                <Button
                                  className="secondary-sm-btn"
                                  disabled={
                                    resumingRunId === message.interrupt.run_id
                                  }
                                  onClick={() =>
                                    onResumeAgentRun(
                                      message.interrupt!.run_id,
                                      "rejected"
                                    )
                                  }
                                >
                                  {devMode ? "拒绝" : "暂不保存"}
                                </Button>
                              </div>
                            )}
                          </div>
                        )}
                        {!devMode &&
                          message.role === "assistant" &&
                          ((message.memories && message.memories.length > 0) ||
                            (message.citations &&
                              message.citations.length > 0)) && (
                            <footer className="message-footer">
                              {message.memories &&
                                message.memories.length > 0 && (
                                  <span className="message-memory-pill">
                                    已结合你的个人记忆回答
                                  </span>
                                )}
                              {message.citations &&
                                message.citations.length > 0 && (
                                  <details
                                    className="citations-details"
                                    aria-label="知识库参考来源"
                                  >
                                    <summary className="citations-summary">
                                      参考了 {message.citations.length}{" "}
                                      处知识库内容
                                    </summary>
                                    <ul className="citations-list">
                                      {message.citations.map((cite, index) => (
                                        <li
                                          key={`${cite.chunk_id}-${index}`}
                                          className="citation-item"
                                        >
                                          <strong>
                                            [{index + 1}] {cite.filename}
                                            {cite.page_number ? ` · 第 ${cite.page_number} 页` : ""}
                                          </strong>
                                          {cite.page_number && <a href={`${API_BASE}/documents/${cite.document_id}/source#page=${cite.page_number}`} target="_blank" rel="noreferrer">查看原文</a>}
                                          <span>{cite.preview}</span>
                                        </li>
                                      ))}
                                    </ul>
                                  </details>
                                )}
                            </footer>
                          )}
                        {devMode &&
                          message.role === "assistant" &&
                          message.citations &&
                          message.citations.length > 0 && (
                            <div
                              className="citations-box"
                              aria-label="知识库参考来源"
                            >
                              <span className="citations-title">
                                参考来源（{message.citations.length}）
                              </span>
                              <ul className="citations-list">
                                {message.citations.map((cite, index) => (
                                  <li
                                    key={`${cite.chunk_id}-${index}`}
                                    className="citation-item"
                                  >
                                    <strong>
                                      [{index + 1}] {cite.filename} · 片段 #
                                      {cite.chunk_index}（相似度{" "}
                                      {Math.round(cite.score * 100)}%）
                                      {cite.page_number ? ` · 第 ${cite.page_number} 页` : ""}
                                    </strong>
                                    {cite.page_number && <a href={`${API_BASE}/documents/${cite.document_id}/source#page=${cite.page_number}`} target="_blank" rel="noreferrer">查看原文</a>}
                                    <span>{cite.preview}</span>
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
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
              onDraftChange(event.target.value)
            }
            onKeyDown={handleComposerKeyDown}
            aria-label="输入消息"
            placeholder="输入问题，按 Enter 发送，Shift + Enter 换行…"
          />
          <div className="composer-toolbar">
            <span className="composer-hint">
              {isStreaming
                ? "正在生成回复，可随时停止"
                : !currentUser
                  ? "登录后可保存历史会话并使用个人知识库"
                  : ragEnabled
                    ? "已开启知识库检索，将优先结合你的文档回答"
                    : "直接对话模式"}
            </span>
            {isStreaming ? (
              <Button
                className="stop-btn"
                type="button"
                onClick={onStopStreaming}
              >
                停止生成
              </Button>
            ) : (
              <Button
                className="send-btn"
                type="submit"
                disabled={draft.trim().length === 0}
              >
                发送
              </Button>
            )}
          </div>
        </form>
      </div>
    </TabsPanel>
  );
}
