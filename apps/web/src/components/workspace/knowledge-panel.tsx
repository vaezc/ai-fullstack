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
} from "@/lib/types";
import { API_BASE } from "@/lib/types";

type KnowledgePanelProps = {
  currentUser: PublicUser | null;
  authChecking: boolean;
  documents: KnowledgeDocument[];
  loading: boolean;
  devMode: boolean;
  documentAsyncUploadEnabled?: boolean;
  onBackToChat: () => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onUploadDocument: (payload: {
    filename: string;
    content: string;
    contentType: string;
  }) => Promise<string | null>;
  onDeleteDocument: (documentId: string) => Promise<string | null>;
  onUploadFile: (file: File) => Promise<string | null>;
  onRetryDocument: (documentId: string) => Promise<string | null>;
  onSeedSamples?: () => Promise<{
    createdCount: number;
    skippedCount: number;
    error?: string;
  }>;
  onSearchDocuments: (
    query: string
  ) => Promise<{ results: RetrievedChunk[]; provider: string; error?: string }>;
};

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDocumentStatus(status: string): string {
  if (status === "ready") return "已就绪";
  if (status === "processing") return "处理中";
  if (status === "pending") return "等待处理";
  if (status === "failed") return "处理失败";
  return status;
}

export function KnowledgePanel({
  currentUser,
  authChecking,
  documents,
  loading,
  devMode,
  documentAsyncUploadEnabled = true,
  onBackToChat,
  onOpenLogin,
  onOpenRegister,
  onUploadDocument,
  onDeleteDocument,
  onUploadFile,
  onRetryDocument,
  onSeedSamples,
  onSearchDocuments,
}: KnowledgePanelProps) {
  const [filename, setFilename] = useState("notes.md");
  const [content, setContent] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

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
        setUploadNotice(
          `「${trimmedName}」已添加到知识库，现在可以在对话中直接提问。`
        );
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    const isBinary = /\.(pdf|png|jpe?g)$/i.test(file.name);
    if (isBinary && !documentAsyncUploadEnabled) {
      setUploadError(
        "当前云端演示版未启用 PDF/图片 OCR 解析，请上传 Markdown/TXT 文件或直接粘贴正文。"
      );
      return;
    }
    if (file.size > (isBinary ? 20 : 2) * 1024 * 1024) {
      setUploadError(`文件过大，最大支持 ${isBinary ? 20 : 2} MB。`);
      return;
    }

    setSubmitting(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const error = isBinary
        ? await onUploadFile(file)
        : await onUploadDocument({
            filename: file.name,
            content: await file.text(),
            contentType: file.type || "text/markdown",
          });
      if (error) {
        setUploadError(error);
      } else {
        setUploadNotice(isBinary
          ? `文件「${file.name}」已上传，处理状态会在下方自动更新。`
          : `文件「${file.name}」已上传并添加到知识库。`);
      }
    } catch {
      setUploadError("文件上传失败，请检查文件后重试。");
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

  async function handleDeleteDocumentClick(documentId: string) {
    setActionError(null);
    const error = await onDeleteDocument(documentId);
    if (error) setActionError(error);
  }

  async function handleSeedSamplesClick() {
    if (!onSeedSamples || seeding) return;
    setSeeding(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const outcome = await onSeedSamples();
      if (outcome.error) {
        setUploadError(outcome.error);
      } else if (outcome.createdCount > 0) {
        setUploadNotice(
          `已导入 ${outcome.createdCount} 份企业 IT/HR 制度样板文档，现在可以直接回到对话页开启「知识库检索」提问。`
        );
      } else {
        setUploadNotice("企业 IT/HR 制度样板文档已在你的知识库中，无需重复导入。");
      }
    } finally {
      setSeeding(false);
    }
  }

  return (
    <TabsPanel className="stage-panel" value="knowledge">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>我的知识库</h1>
          {devMode && <span className="model-chip">pgvector · HNSW · 768d</span>}
        </div>
        <div className="stage-actions">
          {currentUser && onSeedSamples && (
            <Button
              className="primary-sm-btn"
              disabled={seeding || submitting}
              onClick={() => void handleSeedSamplesClick()}
            >
              {seeding ? "正在导入制度…" : "一键导入企业 IT/HR 制度样板"}
            </Button>
          )}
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
                aria-label="正在加载知识库"
              >
                <div className="panel-skeleton-card">
                  <span className="skeleton-line is-lg" style={{ width: "28%" }} />
                  <span className="skeleton-line is-sm" style={{ width: "54%" }} />
                  <span className="skeleton-line" style={{ width: "100%", height: 36 }} />
                  <span className="skeleton-line" style={{ width: "100%", height: 88 }} />
                </div>
                <div className="panel-skeleton-card">
                  <span className="skeleton-line is-lg" style={{ width: "24%" }} />
                  <span className="skeleton-line" style={{ width: "72%" }} />
                  <span className="skeleton-line" style={{ width: "58%" }} />
                </div>
              </div>
            ) : !currentUser ? (
              <div className="knowledge-stage">
                <div className="knowledge-empty-card">
                  <span className="knowledge-badge">个人知识库</span>
                  <h2>沉淀你的专属资料</h2>
                  <p>
                    {documentAsyncUploadEnabled
                      ? "登录后可上传 PDF、图片、Markdown 或 TXT 文档，也可以直接粘贴笔记。在对话中开启「知识库检索」后，AI 会优先结合你的资料给出带出处的回答。"
                      : "登录后可上传 Markdown / TXT 文档或直接粘贴笔记（云端演示版未启用 PDF/图片 OCR，完整版见本地 Docker）。在对话中开启「知识库检索」后，AI 会优先结合你的资料给出带出处的回答。"}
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
                      <strong>
                        {documentAsyncUploadEnabled
                          ? "PDF / 图片 / Markdown / TXT"
                          : "Markdown / TXT（云端演示版）"}
                      </strong>
                    </div>
                    <div>
                      <span>智能引用</span>
                      <strong>回答自动标注出处</strong>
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
                  <section className="knowledge-card" aria-label="上传与添加文档">
                    <div className="knowledge-card-head">
                      <div>
                        <h2>添加知识文档</h2>
                        <p>
                          {documentAsyncUploadEnabled
                            ? "支持 PDF、PNG/JPEG（最大20 MB、PDF最多30页），以及 Markdown/TXT（最大2 MB），也可粘贴正文。"
                            : "当前云端演示版支持 Markdown/TXT（最大 2 MB）及下方粘贴正文；PDF/图片 OCR 解析需在本地 Docker 完整版运行。"}
                        </p>
                      </div>
                      <div>
                        <input
                          ref={fileInputRef}
                          type="file"
                          accept={
                            documentAsyncUploadEnabled
                              ? ".md,.markdown,.txt,.pdf,.png,.jpg,.jpeg,text/plain,text/markdown,application/pdf,image/png,image/jpeg"
                              : ".md,.markdown,.txt,text/plain,text/markdown"
                          }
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
                          placeholder="例如：报销制度.md"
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
                          placeholder="粘贴制度、规范、项目说明或个人笔记…"
                        />
                      </label>
                      <div className="knowledge-form-footer">
                        <span className="composer-hint">
                          {devMode
                            ? "分块参数：500 字符 / 80 字符重叠 · 768d"
                            : "添加后即可在对话中检索引用"}
                        </span>
                        <Button
                          className="send-btn"
                          type="submit"
                          disabled={submitting || content.trim().length === 0}
                        >
                          {submitting ? "正在处理…" : "添加到知识库"}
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

                  <section className="knowledge-card" aria-label="已有文档列表">
                    <div className="knowledge-card-head">
                      <div>
                        <h2>已有文档（{documents.length}）</h2>
                        <p>
                          {loading
                            ? "正在同步知识库…"
                            : "在对话页开启「知识库检索」后，AI 会自动从这些文档中查找依据。"}
                        </p>
                      </div>
                    </div>

                    {loading && documents.length === 0 ? (
                      <div
                        className="doc-skeleton-list"
                        role="status"
                        aria-label="正在加载文档列表"
                      >
                        {["48%", "62%", "40%"].map((width, idx) => (
                          <div key={idx} className="doc-skeleton-item">
                            <div className="doc-skeleton-info">
                              <span className="skeleton-line" style={{ width }} />
                              <span
                                className="skeleton-line is-sm"
                                style={{ width: "28%" }}
                              />
                            </div>
                            <span
                              className="skeleton-pill"
                              style={{ width: 44, height: 22 }}
                            />
                          </div>
                        ))}
                      </div>
                    ) : documents.length === 0 ? (
                      <div className="empty-placeholder">
                        <span className="empty-placeholder-icon" aria-hidden="true">
                          ▤
                        </span>
                        <strong>还没有文档</strong>
                        <span>
                          上传第一份 PDF、图片或文本文档，让 AI 基于你的资料回答问题。
                        </span>
                        <Button
                          className="secondary-sm-btn empty-placeholder-action"
                          type="button"
                          disabled={submitting}
                          onClick={() => fileInputRef.current?.click()}
                        >
                          选择文件上传
                        </Button>
                      </div>
                    ) : (
                      <ul className="doc-list">
                        {documents.map((doc) => (
                          <li key={doc.id} className="doc-item">
                            <div className="doc-info">
                              <strong>{doc.filename}</strong>
                              <span>
                                {formatFileSize(doc.file_size)} ·{" "}
                                {formatDocumentStatus(doc.status)}
                                {devMode ? ` · ${doc.chunk_count} 个切片` : ""}
                              </span>
                              {doc.status === "failed" && <span role="alert">{doc.error_message || "处理失败，请重试。"}</span>}
                            </div>
                            {["application/pdf", "image/png", "image/jpeg"].includes(doc.content_type) && (
                              <a href={`${API_BASE}/documents/${doc.id}/source`} target="_blank" rel="noreferrer">查看原文</a>
                            )}
                            {doc.status === "failed" && (
                              <Button className="ghost-sm-btn" onClick={async () => {
                                setActionError(await onRetryDocument(doc.id));
                              }}>重试</Button>
                            )}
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

                  {devMode && (
                    <section className="knowledge-card" aria-label="向量召回调试">
                      <div className="knowledge-card-head">
                        <div>
                          <h2>pgvector 混合召回调试 (Hybrid RRF)</h2>
                          <p>
                            开发者工具：输入问题，查看 pgvector 语义 + BM25 词法 RRF 融合 Top-3 命中切片与双路排名。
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
                          placeholder="输入检索关键词或问题，例如：差旅住宿上限"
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
                                      [{idx + 1}] {hit.filename} · 片段 #
                                      {hit.chunk_index}
                                      {hit.page_number ? ` · 第 ${hit.page_number} 页` : ""}
                                    </strong>
                                    <span className="rag-tag">
                                      {hit.retrieval_mode === "hybrid"
                                        ? `RRF ${Math.round(hit.score * 100)}%${hit.vector_rank ? ` · 向量#${hit.vector_rank}` : ""}${hit.lexical_rank ? ` / 词法#${hit.lexical_rank}` : ""}`
                                        : `相似度 ${Math.round(hit.score * 100)}%`}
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
                  )}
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
