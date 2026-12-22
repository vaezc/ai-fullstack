"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Dialog,
  DialogBackdrop,
  DialogContent,
  DialogTitle,
} from "@ui-sdk/react/dialog";
import { colorScheme } from "@/lib/theme";
import type { Conversation, ViewMode } from "@/lib/types";

type CommandItem = {
  id: string;
  group: string;
  label: string;
  hint?: string;
  keywords: string;
  action: () => void;
};

type CommandPaletteProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  conversations: Conversation[];
  dockOpen: boolean;
  sidebarOpen: boolean;
  onCreateConversation: () => void;
  onSelectConversation: (id: string) => void;
  onNavigateView: (view: ViewMode) => void;
  onToggleDock: () => void;
  onToggleSidebar: () => void;
};

export function CommandPalette({
  open,
  onOpenChange,
  conversations,
  dockOpen,
  sidebarOpen,
  onCreateConversation,
  onSelectConversation,
  onNavigateView,
  onToggleDock,
  onToggleSidebar,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    function handleGlobalKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onOpenChange(!open);
      }
    }
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIndex(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const base: CommandItem[] = [
      {
        id: "new-chat",
        group: "快捷操作",
        label: "新建对话",
        hint: "开始新任务",
        keywords: "new chat conversation 新建 对话",
        action: () => onCreateConversation(),
      },
      {
        id: "nav-chat",
        group: "工作台视图",
        label: "切换到对话指挥台",
        hint: "Chat",
        keywords: "chat 对话 指挥台",
        action: () => onNavigateView("chat"),
      },
      {
        id: "nav-tickets",
        group: "工作台视图",
        label: "打开企业服务工单台账",
        hint: "Tickets",
        keywords: "ticket 工单 审批",
        action: () => onNavigateView("tickets"),
      },
      {
        id: "nav-knowledge",
        group: "工作台视图",
        label: "打开知识库",
        hint: "Knowledge",
        keywords: "knowledge rag 知识库 文档",
        action: () => onNavigateView("knowledge"),
      },
      {
        id: "nav-memory",
        group: "工作台视图",
        label: "打开长期记忆",
        hint: "Memory",
        keywords: "memory 记忆 偏好",
        action: () => onNavigateView("memory"),
      },
      {
        id: "toggle-dock",
        group: "界面布局",
        label: dockOpen ? "收起右侧伴随工作台" : "展开右侧伴随工作台",
        hint: "Live Workbench",
        keywords: "dock workbench panel 右侧 伴随 面板",
        action: () => onToggleDock(),
      },
      {
        id: "toggle-sidebar",
        group: "界面布局",
        label: sidebarOpen ? "折叠会话列表栏" : "展开会话列表栏",
        hint: "Sidebar",
        keywords: "sidebar 会话 折叠 侧边栏",
        action: () => onToggleSidebar(),
      },
      {
        id: "theme-dark",
        group: "外观主题",
        label: "切换为深色模式",
        hint: "Dark",
        keywords: "theme dark 深色 暗色",
        action: () => colorScheme.set("dark"),
      },
      {
        id: "theme-light",
        group: "外观主题",
        label: "切换为浅色模式",
        hint: "Light",
        keywords: "theme light 浅色 亮色",
        action: () => colorScheme.set("light"),
      },
      {
        id: "theme-system",
        group: "外观主题",
        label: "主题跟随系统",
        hint: "System",
        keywords: "theme system 跟随系统",
        action: () => colorScheme.set("system"),
      },
    ];

    const convItems: CommandItem[] = conversations.slice(0, 8).map((conv) => ({
      id: `conv-${conv.id}`,
      group: "最近会话",
      label: conv.title,
      hint: "跳转会话",
      keywords: `conversation session 会话 ${conv.title}`,
      action: () => onSelectConversation(conv.id),
    }));

    return [...base, ...convItems];
  }, [
    conversations,
    dockOpen,
    sidebarOpen,
    onCreateConversation,
    onNavigateView,
    onSelectConversation,
    onToggleDock,
    onToggleSidebar,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.keywords.toLowerCase().includes(q)
    );
  }, [items, query]);

  const safeIndex = Math.min(activeIndex, Math.max(0, filtered.length - 1));

  function executeItem(item: CommandItem) {
    onOpenChange(false);
    item.action();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogBackdrop className="modal-backdrop" />
      <DialogContent className="cmd-palette-dialog" aria-label="全局命令面板">
        <DialogTitle className="sr-only">全局命令面板</DialogTitle>
        <div className="cmd-palette-search">
          <span className="cmd-palette-icon" aria-hidden="true">
            ⌘
          </span>
          <input
            ref={inputRef}
            className="cmd-palette-input"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex((prev) =>
                  filtered.length > 0 ? (prev + 1) % filtered.length : 0
                );
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex((prev) =>
                  filtered.length > 0
                    ? (prev - 1 + filtered.length) % filtered.length
                    : 0
                );
              } else if (e.key === "Enter" && filtered[safeIndex]) {
                e.preventDefault();
                executeItem(filtered[safeIndex]);
              }
            }}
            placeholder="输入命令、视图或会话名称…"
            aria-label="搜索命令"
          />
          <kbd className="cmd-kbd">ESC</kbd>
        </div>

        <div className="cmd-palette-list" role="listbox">
          {filtered.length === 0 ? (
            <div className="cmd-palette-empty">未找到匹配的命令或会话</div>
          ) : (
            filtered.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={idx === safeIndex}
                className={`cmd-palette-item ${
                  idx === safeIndex ? "is-active" : ""
                }`}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => executeItem(item)}
              >
                <div className="cmd-palette-item-main">
                  <span className="cmd-palette-group">{item.group}</span>
                  <strong>{item.label}</strong>
                </div>
                {item.hint && (
                  <span className="cmd-palette-hint">{item.hint}</span>
                )}
              </button>
            ))
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
