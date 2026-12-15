"use client";

import { useState, type ChangeEvent, type FormEvent } from "react";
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
import type { PublicUser, UserMemory } from "@/lib/types";

type MemoryPanelProps = {
  currentUser: PublicUser | null;
  authChecking: boolean;
  memories: UserMemory[];
  loading: boolean;
  onBackToChat: () => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onCreateMemory: (content: string) => Promise<string | null>;
  onDeleteMemory: (memoryId: string) => Promise<string | null>;
};

function formatCategory(category: string): string {
  if (category === "preference") return "回答偏好";
  if (category === "profile") return "个人背景";
  if (category === "general") return "通用记忆";
  return category;
}

export function MemoryPanel({
  currentUser,
  authChecking,
  memories,
  loading,
  onBackToChat,
  onOpenLogin,
  onOpenRegister,
  onCreateMemory,
  onDeleteMemory,
}: MemoryPanelProps) {
  const [memoryDraft, setMemoryDraft] = useState("");
  const [savingMemory, setSavingMemory] = useState(false);
  const [memoryError, setMemoryError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleDeleteMemoryClick(memoryId: string) {
    setActionError(null);
    const error = await onDeleteMemory(memoryId);
    if (error) setActionError(error);
  }

  async function handleMemorySubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = memoryDraft.trim();
    if (!trimmed) return;
    setSavingMemory(true);
    setMemoryError(null);
    try {
      const err = await onCreateMemory(trimmed);
      if (err) {
        setMemoryError(err);
      } else {
        setMemoryDraft("");
      }
    } finally {
      setSavingMemory(false);
    }
  }

  return (
    <TabsPanel className="stage-panel" value="memory">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>个人记忆</h1>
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
                aria-label="正在加载个人记忆"
              >
                <div className="panel-skeleton-card">
                  <span className="skeleton-line is-lg" style={{ width: "26%" }} />
                  <span className="skeleton-line is-sm" style={{ width: "58%" }} />
                  <span className="skeleton-line" style={{ width: "100%", height: 36 }} />
                </div>
                <div className="panel-skeleton-card">
                  <span className="skeleton-line is-lg" style={{ width: "24%" }} />
                  <span className="skeleton-line" style={{ width: "68%" }} />
                  <span className="skeleton-line" style={{ width: "52%" }} />
                </div>
              </div>
            ) : !currentUser ? (
              <div className="knowledge-stage">
                <div className="knowledge-empty-card">
                  <span className="knowledge-badge">跨会话记忆</span>
                  <h2>让 AI 记住你的偏好与习惯</h2>
                  <p>
                    登录后，你可以保存自己的角色背景与沟通偏好。无论开启哪个新对话，AI 都会自然遵循这些设定，无需每次重复说明。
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
                  <div className="knowledge-specs">
                    <div>
                      <span>跨会话生效</span>
                      <strong>新对话自动应用</strong>
                    </div>
                    <div>
                      <span>可控可管理</span>
                      <strong>随时新增或删除</strong>
                    </div>
                    <div>
                      <span>隐私保护</span>
                      <strong>仅当前账号可见</strong>
                    </div>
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
                <section className="knowledge-card" aria-label="添加个人记忆">
                  <div className="knowledge-card-head">
                    <div>
                      <h2>添加个人记忆</h2>
                      <p>
                        除了手动添加，你在对话中自然提到自己的身份或偏好时，AI 也会主动询问是否为你记住。
                      </p>
                    </div>
                  </div>

                  <form
                    className="recall-form"
                    onSubmit={(event) => void handleMemorySubmit(event)}
                  >
                    <Input
                      aria-label="新增长期记忆"
                      value={memoryDraft}
                      onChange={(event: ChangeEvent<HTMLInputElement>) =>
                        setMemoryDraft(event.target.value)
                      }
                      placeholder="例如：回答技术问题时先给结论再给理由，尽量简洁"
                    />
                    <Button
                      className="send-btn"
                      type="submit"
                      disabled={savingMemory || memoryDraft.trim().length === 0}
                    >
                      {savingMemory ? "保存中…" : "保存记忆"}
                    </Button>
                  </form>

                  {memoryError && (
                    <div className="knowledge-alert" role="alert">
                      {memoryError}
                    </div>
                  )}
                </section>

                <section className="knowledge-card" aria-label="已保存的个人记忆">
                  <div className="knowledge-card-head">
                    <div>
                      <h2>已保存的记忆（{memories.length}）</h2>
                      <p>新对话将自动结合这些记忆回答，你可以随时删除。</p>
                    </div>
                  </div>

                  {loading && memories.length === 0 ? (
                    <div
                      className="doc-skeleton-list"
                      role="status"
                      aria-label="正在加载已保存记忆"
                    >
                      {["64%", "52%", "74%"].map((width, idx) => (
                        <div key={idx} className="doc-skeleton-item">
                          <div className="doc-skeleton-info">
                            <span className="skeleton-line" style={{ width }} />
                            <span
                              className="skeleton-line is-sm"
                              style={{ width: "22%" }}
                            />
                          </div>
                          <span
                            className="skeleton-pill"
                            style={{ width: 44, height: 22 }}
                          />
                        </div>
                      ))}
                    </div>
                  ) : memories.length === 0 ? (
                    <div className="empty-placeholder">
                      <span className="empty-placeholder-icon" aria-hidden="true">
                        ✦
                      </span>
                      <strong>还没有保存任何记忆</strong>
                      <span>
                        添加你的职业背景、常用技术栈或回答风格，让每次对话更懂你。
                      </span>
                    </div>
                  ) : (
                    <ul className="doc-list">
                      {memories.map((mem) => (
                        <li key={mem.id} className="doc-item">
                          <div className="doc-info">
                            <strong>{mem.content}</strong>
                            <span>{formatCategory(mem.category)}</span>
                          </div>
                          <Button
                            className="ghost-sm-btn"
                            aria-label={`删除记忆 ${mem.content.slice(0, 12)}`}
                            onClick={() => void handleDeleteMemoryClick(mem.id)}
                          >
                            删除
                          </Button>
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
        <ScrollAreaScrollbar className="scroll-bar">
          <ScrollAreaThumb className="scroll-thumb" />
        </ScrollAreaScrollbar>
      </ScrollArea>
    </TabsPanel>
  );
}
