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
  sidebarOpen?: boolean;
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
  onToggleSidebar?: () => void;
  onOpenCommandPalette?: () => void;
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
  sidebarOpen = true,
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
  onToggleSidebar,
  onOpenCommandPalette,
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
    <div
      className={`cockpit-nav-shell ${sidebarOpen ? "is-expanded" : "is-collapsed"}`}
    >
      <nav className="activity-rail" aria-label="主功能导航栏">
        <div className="rail-top">
          <div className="rail-brand" title="AI Workspace Cockpit">
            <span className="brand-badge" aria-hidden="true">
              A
            </span>
          </div>

          <TabsList className="rail-tabs" aria-label="功能视图切换">
            <TabsTab className="rail-tab" value="chat" title="对话指挥台">
              <svg
                className="rail-icon"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <path d="M4 6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 3V6Z" />
              </svg>
              <span className="rail-label">对话</span>
            </TabsTab>
            <TabsTab className="rail-tab" value="knowledge" title="企业知识库">
              <svg
                className="rail-icon"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z" />
                <path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20" />
              </svg>
              <span className="rail-label">知识库</span>
            </TabsTab>
            <TabsTab className="rail-tab" value="tickets" title="服务工单台账">
              <svg
                className="rail-icon"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <rect x="4" y="4" width="16" height="16" rx="2.5" />
                <path d="M8 9h8M8 13h5M8 17h3" />
              </svg>
              <span className="rail-label">
                工单{ticketCount > 0 ? ` (${ticketCount})` : ""}
              </span>
              {ticketCount > 0 && (
                <span className="rail-badge" aria-hidden="true">
                  {ticketCount > 99 ? "99+" : ticketCount}
                </span>
              )}
            </TabsTab>
            <TabsTab className="rail-tab" value="memory" title="长期记忆">
              <svg
                className="rail-icon"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="8" />
                <path d="M12 8v4l2.5 2.5" />
              </svg>
              <span className="rail-label">
                记忆{memoryCount > 0 ? ` (${memoryCount})` : ""}
              </span>
            </TabsTab>
          </TabsList>
        </div>

        <div className="rail-bottom">
          {onOpenCommandPalette && (
            <button
              type="button"
              className="rail-action-btn"
              title="打开全局命令面板 (⌘K)"
              aria-label="打开全局命令面板"
              onClick={onOpenCommandPalette}
            >
              <span className="rail-kbd">⌘K</span>
            </button>
          )}
          {onToggleSidebar && (
            <button
              type="button"
              className="rail-action-btn"
              title={sidebarOpen ? "折叠会话侧栏" : "展开会话侧栏"}
              aria-label={sidebarOpen ? "折叠会话侧栏" : "展开会话侧栏"}
              onClick={onToggleSidebar}
            >
              <svg
                className="rail-icon"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="M9 4v16" />
              </svg>
            </button>
          )}
        </div>
      </nav>

      {sidebarOpen && (
        <aside className="sidebar" aria-label="工作台导航与会话">
          <div className="sidebar-brand">
            <div className="brand-identity">
              <div>
                <strong className="brand-name">AI Workspace</strong>
                <span className="brand-sub">Agent Cockpit 驾驶舱</span>
              </div>
            </div>
            <Button className="new-chat-btn" onClick={onCreateConversation}>
              新建对话
            </Button>
          </div>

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
                        <span
                          className="skeleton-line is-sm"
                          style={{ width: "36%" }}
                        />
                      </div>
                    ))}
                  </div>
                ) : conversations.length === 0 ? (
                  <div className="sidebar-empty-state">
                    <strong>暂无历史会话</strong>
                    <span>点击上方「新建对话」或按 ⌘K 开始</span>
                  </div>
                ) : (
                  <ul className="conversation-list" aria-label="会话列表">
                    {conversations.map((conv) => {
                      const isActive =
                        conv.id === activeConversationId &&
                        activeView === "chat";
                      const count =
                        conv.messages.length || conv.messageCount || 0;
                      const showDelete = Boolean(currentUser && conv.persisted);
                      return (
                        <li
                          key={conv.id}
                          className={`conversation-row ${
                            isActive ? "is-active" : ""
                          } ${showDelete ? "has-delete" : ""}`}
                        >
                          <Button
                            className={`conversation-item ${
                              isActive ? "is-active" : ""
                            }`}
                            onClick={() => onSelectConversation(conv.id)}
                          >
                            <span className="conversation-title">
                              {conv.title}
                            </span>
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
                  <span
                    className="skeleton-line is-sm"
                    style={{ width: "82%" }}
                  />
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
                <Button
                  className="inspector-trigger-btn"
                  onClick={onOpenInspector}
                >
                  链路调试
                  {logCount > 0 && (
                    <span className="count-pill">{logCount}</span>
                  )}
                </Button>
              </div>
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
