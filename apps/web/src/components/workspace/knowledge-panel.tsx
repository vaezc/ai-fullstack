"use client";

import { Button } from "@ui-sdk/react/button";
import { TabsPanel } from "@ui-sdk/react/tabs";

type KnowledgePanelProps = {
  onBackToChat: () => void;
};

export function KnowledgePanel({ onBackToChat }: KnowledgePanelProps) {
  return (
    <TabsPanel className="stage-panel" value="knowledge">
      <header className="stage-header">
        <div className="stage-title-group">
          <h1>知识库文档</h1>
          <span className="model-chip">pgvector · HNSW · 1536d</span>
        </div>
        <div className="stage-actions">
          <Button className="secondary-sm-btn" onClick={onBackToChat}>
            返回对话
          </Button>
        </div>
      </header>

      <div className="knowledge-stage">
        <div className="knowledge-empty-card">
          <span className="knowledge-badge">RAG 向量检索库</span>
          <h2>文档索引已就绪</h2>
          <p>
            PostgreSQL 中的 <code>documents</code> 与{" "}
            <code>document_chunks</code>（HNSW
            余弦索引）表已迁移完成。文档上传、切片与向量入库接口将在 Day 5
            接入此处。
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
  );
}
