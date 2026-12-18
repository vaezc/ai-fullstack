"use client";

import { useEffect, useState } from "react";
import { Avatar, AvatarFallback } from "@ui-sdk/react/avatar";
import { Button } from "@ui-sdk/react/button";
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
import { TabsList, TabsTab } from "@ui-sdk/react/tabs";
import { colorScheme } from "@/lib/theme";
import type {
  Conversation,
  HealthSnapshot,
  PublicUser,
  UsageSummary,
  ViewMode,
} from "@/lib/types";

type SidebarProps = {
  activeView: ViewMode;
  conversations: Conversation[];
  activeConversationId: string;
  currentUser: PublicUser | null;
  authChecking: boolean;
  conversationsLoading: boolean;
  usageSummary: UsageSummary | null;
  usageLoading: boolean;
  themeValue: string;
  devMode: boolean;
  devModeAllowed?: boolean;
  health: HealthSnapshot;
  logCount: number;
  memoryCount: number;
  ticketCount?: number;
  onCreateConversation: () => void;
  onSelectConversation: (conversationId: string) => void;
  onDeleteConversation: (conversationId: string) => void;
  onOpenLogin: () => void;
  onOpenRegister: () => void;
  onLogout: () => void;
  onRefreshUsage: () => void;
  onDevModeChange: (enabled: boolean) => void;
  onOpenInspector: () => void;
};

function getUserInitial(user: PublicUser): string {
  const source = (user.display_name || user.email || "U").trim();
  return source.slice(0, 1).toUpperCase();
}

export function Sidebar({
  activeView,
  conversations,
  activeConversationId,
  currentUser,
  authChecking,
  conversationsLoading,
  usageSummary,
  usageLoading,
  themeValue,
  devMode,
  devModeAllowed = true,
  health,
  logCount,
  memoryCount,
  ticketCount = 0,
  onCreateConversation,
  onSelectConversation,
  onDeleteConversation,
  onOpenLogin,
  onOpenRegister,
  onLogout,
  onRefreshUsage,
  onDevModeChange,
  onOpenInspector,
}: SidebarProps) {
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  const resolvedThemeValue = mounted ? themeValue : "system";
  const healthLabel = health.checking
    ? "检测连接中…"
    : health.error
      ? "后端未连接或降级"
      : "服务就绪";

  return (
    <aside className="sidebar" aria-label="工作台导航与会话">
      <div className="sidebar-brand">
        <div className="brand-identity">
          <span className="brand-badge" aria-hidden="true">
            A
          </span>
          <div>
            <strong className="brand-name">AI Workspace</strong>
            <span className="brand-sub">知识与对话工作台</span>
          </div>
        </div>
        <Button className="new-chat-btn" onClick={onCreateConversation}>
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
        <TabsTab className="nav-tab" value="tickets">
          工单{ticketCount > 0 ? ` (${ticketCount})` : ""}
        </TabsTab>
        <TabsTab className="nav-tab" value="memory">
          记忆{memoryCount > 0 ? ` (${memoryCount})` : ""}
        </TabsTab>
      </TabsList>

      <div className="sidebar-section-label">最近会话</div>
      <ScrollArea className="conversation-scroll">
        <ScrollAreaViewport className="conversation-viewport">
          <ScrollAreaContent className="conversation-scroll-content">
            {authChecking || conversationsLoading ? (
              <div
                className="conversation-skeleton-list"
                role="status"
                aria-label="正在加载会话列表"
              >
                {["72%", "58%", "84%", "64%"].map((width, idx) => (
                  <div key={idx} className="conversation-skeleton-item">
                    <span className="skeleton-line" style={{ width }} />
                    <span className="skeleton-line is-sm" style={{ width: "36%" }} />
                  </div>
                ))}
              </div>
            ) : conversations.length === 0 ? (
              <div className="sidebar-empty-state">
                <strong>暂无历史会话</strong>
                <span>点击上方「新建对话」开始提问</span>
              </div>
            ) : (
              <ul className="conversation-list" aria-label="会话列表">
                {conversations.map((conv) => {
                  const isActive =
                    conv.id === activeConversationId && activeView === "chat";
                  const count = conv.messages.length || conv.messageCount || 0;
                  const showDelete = Boolean(currentUser && conv.persisted);
                  return (
                    <li
                      key={conv.id}
                      className={`conversation-row ${isActive ? "is-active" : ""} ${
                        showDelete ? "has-delete" : ""
                      }`}
                    >
                      <Button
                        className={`conversation-item ${isActive ? "is-active" : ""}`}
                        onClick={() => onSelectConversation(conv.id)}
                      >
                        <span className="conversation-title">{conv.title}</span>
                        <span className="conversation-meta">
                          {count > 0
                            ? `${count} 条消息`
                            : devMode
                              ? conv.model
                              : "暂无消息"}
                        </span>
                      </Button>
                      {showDelete && (
                        <Button
                          className="conversation-delete-btn"
                          aria-label={`删除会话 ${conv.title}`}
                          title="删除会话"
                          onClick={() => onDeleteConversation(conv.id)}
                        >
                          ×
                        </Button>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </ScrollAreaContent>
        </ScrollAreaViewport>
        <ScrollAreaScrollbar className="scroll-bar">
          <ScrollAreaThumb className="scroll-thumb" />
        </ScrollAreaScrollbar>
      </ScrollArea>

      <div className="sidebar-footer">
        {authChecking ? (
          <div
            className="account-card is-loading"
            role="status"
            aria-label="正在恢复登录状态"
          >
            <span className="skeleton-circle" />
            <div className="account-skeleton-lines">
              <span className="skeleton-line" style={{ width: "56%" }} />
              <span className="skeleton-line is-sm" style={{ width: "82%" }} />
            </div>
          </div>
        ) : currentUser ? (
          <>
            <div className="account-card">
              <Avatar className="user-avatar">
                <AvatarFallback className="user-avatar-fallback">
                  {getUserInitial(currentUser)}
                </AvatarFallback>
              </Avatar>
              <div className="account-info">
                <strong>{currentUser.display_name || "已登录用户"}</strong>
                <span>{currentUser.email}</span>
              </div>
              <Button className="ghost-sm-btn" onClick={onLogout}>
                退出
              </Button>
            </div>

            {devMode && (
              <div className="usage-card" aria-label="Token 用量统计">
                <div className="usage-info">
                  <span className="usage-label">Token 用量</span>
                  <strong>
                    {usageSummary
                      ? `${usageSummary.total_tokens} tokens · ${usageSummary.request_count} 次`
                      : usageLoading
                        ? "加载中…"
                        : "0 tokens · 0 次"}
                  </strong>
                </div>
                <Button
                  className="ghost-sm-btn"
                  disabled={usageLoading}
                  onClick={onRefreshUsage}
                >
                  {usageLoading ? "刷新中" : "刷新用量"}
                </Button>
              </div>
            )}
          </>
        ) : (
          <div className="account-card is-guest">
            <div className="account-info">
              <strong>未登录访客</strong>
              <span>登录后可保存对话历史与个人知识库</span>
            </div>
            <div className="account-actions">
              <Button className="secondary-sm-btn" onClick={onOpenLogin}>
                登录
              </Button>
              <Button className="primary-sm-btn" onClick={onOpenRegister}>
                注册账号
              </Button>
            </div>
          </div>
        )}

        <div className="theme-row">
          <span className="theme-label">外观</span>
          <SegmentedControl
            className="theme-control"
            aria-label="主题模式"
            value={resolvedThemeValue}
            onValueChange={(next) => {
              if (next === "light" || next === "dark" || next === "system") {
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

        {devModeAllowed && (
          <label className="dev-mode-row">
            <span className="dev-mode-label">开发者模式</span>
            <Switch
              checked={devMode}
              onCheckedChange={(checked) => onDevModeChange(checked)}
            >
              <SwitchThumb className="switch-thumb" />
            </Switch>
          </label>
        )}

        {devModeAllowed && devMode && (
          <div className="status-bar">
            <span
              className={`status-indicator ${
                health.checking
                  ? "is-checking"
                  : health.error
                    ? "is-bad"
                    : "is-ok"
              }`}
            >
              <span className="status-dot" aria-hidden="true" />
              {healthLabel}
            </span>
            <Button className="inspector-trigger-btn" onClick={onOpenInspector}>
              链路调试
              {logCount > 0 && <span className="count-pill">{logCount}</span>}
            </Button>
          </div>
        )}
      </div>
    </aside>
  );
}
