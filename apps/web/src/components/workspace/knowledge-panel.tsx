"use client";

import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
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
import { Textarea } from "@ui-sdk/react/textarea";
import type {
  KnowledgeDocument,
  PublicUser,
  RetrievedChunk,
  UserMemory,
} from "@/lib/types";

type KnowledgePanelProps = {
  currentUser: PublicUser | null;
  documents: KnowledgeDocument[];
  memories: UserMemory[];
  loading: boolean;
  onBackToChat: () => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onUploadDocument: (payload: {
    filename: string;
    content: string;
    contentType: string;
  }) => Promise<string | null>;
  onDeleteDocument: (documentId: string) => Promise<string | null>;
  onSearchDocuments: (
    query: string
  ) => Promise<{ results: RetrievedChunk[]; provider: string; error?: string }>;
  onCreateMemory: (content: string) => Promise<string | null>;
  onDeleteMemory: (memoryId: string) => Promise<string | null>;
};

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function KnowledgePanel({
  currentUser,
  documents,
  memories,
  loading,
  onBackToChat,
  onOpenLogin,
  onOpenRegister,
  onUploadDocument,
  onDeleteDocument,
  onSearchDocuments,
  onCreateMemory,
  onDeleteMemory,
}: KnowledgePanelProps) {
  const [filename, setFilename] = useState("notes.md");
  const [content, setContent] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [memoryDraft, setMemoryDraft] = useState("");
  const [savingMemory, setSavingMemory] = useState(false);
  const [memoryError, setMemoryError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchProvider, setSearchProvider] = useState<string | null>(null);
  const [searchResults, setSearchResults] = useState<RetrievedChunk[] | null>(
    null
  );
  const [searchError, setSearchError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  async function handleTextSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedName = filename.trim();
    const trimmedContent = content.trim();
    if (!trimmedName || !trimmedContent) {
      setUploadError("请填写文档名称与正文内容。");
      return;
    }

    setSubmitting(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const error = await onUploadDocument({
        filename: trimmedName,
        content: trimmedContent,
        contentType: trimmedName.endsWith(".txt")
          ? "text/plain"
          : "text/markdown",
      });
      if (error) {
        setUploadError(error);
      } else {
        setContent("");
        setUploadNotice(`「${trimmedName}」已分块并写入 pgvector 向量索引。`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    setSubmitting(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const text = await file.text();
      const error = await onUploadDocument({
        filename: file.name,
        content: text,
        contentType: file.type || "text/markdown",
      });
      if (error) {
        setUploadError(error);
      } else {
        setUploadNotice(`文件「${file.name}」已上传并写入 pgvector。`);
      }
    } catch {
      setUploadError("读取本地文件失败，请确认文件为 UTF-8 编码的 .md 或 .txt。");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSearchSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = searchQuery.trim();
    if (!trimmed) return;
    setSearching(true);
    setSearchError(null);
    try {
      const outcome = await onSearchDocuments(trimmed);
      if (outcome.error) {
        setSearchError(outcome.error);
      } else {
        setSearchProvider(outcome.provider);
        setSearchResults(outcome.results);
      }
    } finally {
      setSearching(false);
    }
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

  async function handleDeleteDocumentClick(documentId: string) {
    setActionError(null);
    const error = await onDeleteDocument(documentId);
    if (error) setActionError(error);
  }

  async function handleDeleteMemoryClick(memoryId: string) {
    setActionError(null);
    const error = await onDeleteMemory(memoryId);
    if (error) setActionError(error);
  }

  return (
    <TabsPanel className="stage-panel" value="knowledge">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>知识库文档</h1>
          <span className="model-chip">pgvector · HNSW · 768d</span>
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
            {!currentUser ? (
              <div className="knowledge-stage">
                <div className="knowledge-empty-card">
                  <span className="knowledge-badge">RAG 向量检索库</span>
                  <h2>文档索引已就绪</h2>
                  <p>
                    登录后可上传 <code>.md</code> / <code>.txt</code>{" "}
                    文档或直接粘贴文本，后端自动完成分块、768 维向量化并写入
                    PostgreSQL <code>pgvector</code>（HNSW 余弦索引）。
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
                      <span>支持格式</span>
                      <strong>Markdown / TXT</strong>
                    </div>
                    <div>
                      <span>向量维度</span>
                      <strong>768 dims (EmbeddingGemma 2)</strong>
                    </div>
                    <div>
                      <span>数据隔离</span>
                      <strong>按用户隔离 &amp; 级联清理</strong>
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
                <section className="knowledge-card" aria-label="上传与入库文档">
                  <div className="knowledge-card-head">
                    <div>
                      <h2>上传或新建知识文档</h2>
                      <p>支持上传 .md / .txt 文件，或直接粘贴正文切片入库。</p>
                    </div>
                    <div>
                      <input
                        ref={fileInputRef}
                        type="file"
                        accept=".md,.markdown,.txt,text/plain,text/markdown"
                        hidden
                        onChange={(event) => void handleFileChange(event)}
                      />
                      <Button
                        className="secondary-sm-btn"
                        type="button"
                        disabled={submitting}
                        onClick={() => fileInputRef.current?.click()}
                      >
                        选择文件上传
                      </Button>
                    </div>
                  </div>

                  <form
                    className="knowledge-form"
                    onSubmit={(event) => void handleTextSubmit(event)}
                  >
                    <label className="knowledge-field">
                      <span>文档名称</span>
                      <Input
                        value={filename}
                        onChange={(event: ChangeEvent<HTMLInputElement>) =>
                          setFilename(event.target.value)
                        }
                        placeholder="例如：architecture.md"
                      />
                    </label>
                    <label className="knowledge-field">
                      <span>文档正文</span>
                      <Textarea
                        className="knowledge-textarea"
                        rows={5}
                        value={content}
                        onChange={(event: ChangeEvent<HTMLTextAreaElement>) =>
                          setContent(event.target.value)
                        }
                        placeholder="粘贴 Markdown 或纯文本内容，系统将按段落切分并计算 768 维向量…"
                      />
                    </label>
                    <div className="knowledge-form-footer">
                      <span className="composer-hint">
                        分块参数：500 字符 / 80 字符重叠
                      </span>
                      <Button
                        className="send-btn"
                        type="submit"
                        disabled={submitting || content.trim().length === 0}
                      >
                        {submitting ? "切片入库中…" : "切片并入库"}
                      </Button>
                    </div>
                  </form>

                  {uploadNotice && (
                    <div className="knowledge-notice" role="status">
                      {uploadNotice}
                    </div>
                  )}
                  {uploadError && (
                    <div className="knowledge-alert" role="alert">
                      {uploadError}
                    </div>
                  )}
                </section>

                <section className="knowledge-card" aria-label="已入库文档列表">
                  <div className="knowledge-card-head">
                    <div>
                      <h2>已入库文档（{documents.length}）</h2>
                      <p>
                        {loading
                          ? "正在同步知识库…"
                          : "在对话页开启「知识库检索」后将自动召回这些切片。"}
                      </p>
                    </div>
                  </div>

                  {documents.length === 0 ? (
                    <div className="knowledge-empty-inline">
                      <strong>文档索引已就绪</strong>
                      <span>
                        当前还没有知识文档，上传第一份 Markdown 或 TXT 开始 RAG
                        检索。
                      </span>
                    </div>
                  ) : (
                    <ul className="doc-list">
                      {documents.map((doc) => (
                        <li key={doc.id} className="doc-item">
                          <div className="doc-info">
                            <strong>{doc.filename}</strong>
                            <span>
                              {doc.chunk_count} 个切片 ·{" "}
                              {formatFileSize(doc.file_size)} · 状态：{doc.status}
                            </span>
                          </div>
                          <Button
                            className="ghost-sm-btn"
                            aria-label={`删除文档 ${doc.filename}`}
                            onClick={() => void handleDeleteDocumentClick(doc.id)}
                          >
                            删除
                          </Button>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>

                <section className="knowledge-card" aria-label="向量召回测试">
                  <div className="knowledge-card-head">
                    <div>
                      <h2>pgvector 召回测试</h2>
                      <p>
                        输入一个问题，验证余弦相似度 Top-3 命中的文档切片与分数。
                      </p>
                    </div>
                    {searchProvider && (
                      <span className="model-chip">{searchProvider}</span>
                    )}
                  </div>

                  <form
                    className="recall-form"
                    onSubmit={(event) => void handleSearchSubmit(event)}
                  >
                    <Input
                      aria-label="向量检索问题"
                      value={searchQuery}
                      onChange={(event: ChangeEvent<HTMLInputElement>) =>
                        setSearchQuery(event.target.value)
                      }
                      placeholder="输入检索关键词或问题，例如：HNSW 余弦索引"
                    />
                    <Button
                      className="send-btn"
                      type="submit"
                      disabled={searching || searchQuery.trim().length === 0}
                    >
                      {searching ? "检索中…" : "测试召回"}
                    </Button>
                  </form>

                  {searchError && (
                    <div className="knowledge-alert" role="alert">
                      {searchError}
                    </div>
                  )}

                  {searchResults !== null && (
                    <div className="recall-results">
                      {searchResults.length === 0 ? (
                        <p className="recall-empty">
                          未命中任何切片，请先上传相关文档。
                        </p>
                      ) : (
                        <ol className="recall-list">
                          {searchResults.map((hit, idx) => (
                            <li key={hit.chunk_id} className="recall-item">
                              <header className="recall-item-head">
                                <strong>
                                  [{idx + 1}] {hit.filename} · 片段 #{hit.chunk_index}
                                </strong>
                                <span className="rag-tag">
                                  相似度 {Math.round(hit.score * 100)}%
                                </span>
                              </header>
                              <p>{hit.content}</p>
                            </li>
                          ))}
                        </ol>
                      )}
                    </div>
                  )}
                </section>

                <section
                  className="knowledge-card"
                  aria-label="跨会话长期记忆管理"
                >
                  <div className="knowledge-card-head">
                    <div>
                      <h2>跨会话长期记忆（{memories.length}）</h2>
                      <p>
                        跨对话自动召回的个人偏好与背景；也可在对话中说「记住：…」触发人工审批写入。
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
                      placeholder="例如：回答前端问题时请优先使用 TypeScript 与简洁示例"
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

                  {memories.length === 0 ? (
                    <p className="recall-empty">
                      暂无跨会话长期记忆。保存后，新建任意对话都会自动按相关性注入。
                    </p>
                  ) : (
                    <ul className="doc-list">
                      {memories.map((mem) => (
                        <li key={mem.id} className="doc-item">
                          <div className="doc-info">
                            <strong>{mem.content}</strong>
                            <span>分类：{mem.category}</span>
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
