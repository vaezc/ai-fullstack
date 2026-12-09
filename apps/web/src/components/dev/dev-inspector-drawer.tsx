"use client";

import { Button } from "@ui-sdk/react/button";
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from "@ui-sdk/react/drawer";
import {
  ScrollArea,
  ScrollAreaContent,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from "@ui-sdk/react/scroll-area";
import {
  TRACE_STAGE_LABELS,
  type HealthSnapshot,
  type RequestLogEntry,
} from "@/lib/types";

type DevInspectorDrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  health: HealthSnapshot;
  onRefreshHealth: () => void;
  logs: RequestLogEntry[];
  selectedLogId: string | null;
  onSelectLog: (id: string) => void;
};

export function DevInspectorDrawer({
  open,
  onOpenChange,
  health,
  onRefreshHealth,
  logs,
  selectedLogId,
  onSelectLog,
}: DevInspectorDrawerProps) {
  const activeLog =
    logs.find((item) => item.id === selectedLogId) ?? logs[0] ?? null;

  return (
    <Drawer side="right" open={open} onOpenChange={onOpenChange}>
      <DrawerBackdrop className="drawer-backdrop" />
      <DrawerContent className="drawer-panel">
        <div className="drawer-header">
          <div>
            <DrawerTitle className="drawer-title">后端链路与健康状态</DrawerTitle>
            <DrawerDescription className="drawer-description">
              实时核对 PostgreSQL / Redis 就绪探活，以及开发态请求轨迹。
            </DrawerDescription>
          </div>
          <DrawerClose className="icon-close-btn" aria-label="关闭调试抽屉">
            <span aria-hidden="true">✕</span>
          </DrawerClose>
        </div>

        <ScrollArea className="drawer-scroll">
          <ScrollAreaViewport className="drawer-viewport">
            <ScrollAreaContent className="drawer-body">
              <section className="inspector-card" aria-labelledby="infra-health-heading">
                <div className="inspector-card-head">
                  <h3 id="infra-health-heading">基础设施探活 · GET /health/ready</h3>
                  <Button
                    className="ghost-sm-btn"
                    onClick={onRefreshHealth}
                    disabled={health.checking}
                  >
                    {health.checking ? "检测中…" : "重新检测"}
                  </Button>
                </div>

                <div className="health-grid" aria-live="polite">
                  <div className="health-row">
                    <span>API 服务</span>
                    <span className={health.error ? "badge-bad" : health.checks ? "badge-ok" : "badge-muted"}>
                      {health.checking
                        ? "检测中"
                        : health.error
                          ? "不可用或依赖异常"
                          : "就绪"}
                    </span>
                  </div>
                  {health.checks &&
                    Object.entries(health.checks).map(([name, value]) => (
                      <div className="health-row" key={name}>
                        <code>{name}</code>
                        <span className={value === "ok" ? "badge-ok" : "badge-bad"}>
                          {value === "ok" ? "ok" : value}
                        </span>
                      </div>
                    ))}
                </div>
              </section>

              <section className="inspector-card" aria-labelledby="request-trace-heading">
                <div className="inspector-card-head">
                  <h3 id="request-trace-heading">最近请求执行链路</h3>
                  {logs.length > 0 && (
                    <span className="muted-caption">{logs.length} 条记录</span>
                  )}
                </div>

                {!activeLog ? (
                  <div className="inspector-empty">
                    <p>尚无接口调用记录。</p>
                    <p className="muted-caption">
                      创建账号或触发后端请求后，这里会展示 <code>request_id</code>、SQL 模板与事务提交时间线。
                    </p>
                  </div>
                ) : (
                  <>
                    {logs.length > 1 && (
                      <div className="log-switcher" role="list" aria-label="请求历史列表">
                        {logs.map((entry) => {
                          const isCurrent = entry.id === activeLog.id;
                          return (
                            <Button
                              key={entry.id}
                              className={`log-pill ${isCurrent ? "is-active" : ""}`}
                              onClick={() => onSelectLog(entry.id)}
                            >
                              <span>
                                {entry.method} {entry.path}
                              </span>
                              <span
                                className={
                                  entry.status >= 200 && entry.status < 300
                                    ? "status-ok-text"
                                    : "status-bad-text"
                                }
                              >
                                {entry.status}
                              </span>
                            </Button>
                          );
                        })}
                      </div>
                    )}

                    <div className="request-meta-grid">
                      <div>
                        <span className="meta-label">接口</span>
                        <code>
                          {activeLog.method} {activeLog.path}
                        </code>
                      </div>
                      <div>
                        <span className="meta-label">状态码</span>
                        <strong
                          className={
                            activeLog.status >= 200 && activeLog.status < 300
                              ? "status-ok-text"
                              : "status-bad-text"
                          }
                        >
                          HTTP {activeLog.status}
                        </strong>
                      </div>
                      <div>
                        <span className="meta-label">往返耗时</span>
                        <strong>{activeLog.durationMs} ms</strong>
                      </div>
                      <div className="meta-full">
                        <span className="meta-label">请求编号 (request_id)</span>
                        <code>{activeLog.result.request_id ?? "未返回"}</code>
                      </div>
                    </div>

                    {activeLog.result.trace && activeLog.result.trace.length > 0 ? (
                      <ol className="trace-timeline" aria-label="后端实际执行步骤">
                        {activeLog.result.trace.map((step, index) => (
                          <li key={`${step.event}-${index}`}>
                            <span className="trace-step-num" aria-hidden="true">
                              {String(index + 1).padStart(2, "0")}
                            </span>
                            <div className="trace-step-body">
                              <div className="trace-step-head">
                                <strong>{TRACE_STAGE_LABELS[step.event]?.[0] ?? step.event}</strong>
                                <time>+{step.elapsed_ms.toFixed(2)} ms</time>
                              </div>
                              <span className="trace-step-loc">
                                {TRACE_STAGE_LABELS[step.event]?.[1] ?? step.event}
                              </span>
                              {step.statement && (
                                <pre className="inspector-code">
                                  <code>{step.statement}</code>
                                </pre>
                              )}
                            </div>
                          </li>
                        ))}
                      </ol>
                    ) : (
                      <p className="muted-caption">当前环境未返回开发调试轨迹。</p>
                    )}

                    <div className="payload-blocks">
                      <div>
                        <h4>请求摘要（已脱敏）</h4>
                        <pre className="inspector-code">
                          {JSON.stringify(activeLog.requestSummary, null, 2)}
                        </pre>
                      </div>
                      <div>
                        <h4>响应内容</h4>
                        <pre className="inspector-code">
                          {JSON.stringify(
                            activeLog.result.user ?? activeLog.result.detail ?? activeLog.result,
                            null,
                            2
                          )}
                        </pre>
                      </div>
                    </div>
                  </>
                )}
              </section>
            </ScrollAreaContent>
          </ScrollAreaViewport>
          <ScrollAreaScrollbar className="scroll-bar">
            <ScrollAreaThumb className="scroll-thumb" />
          </ScrollAreaScrollbar>
        </ScrollArea>
      </DrawerContent>
    </Drawer>
  );
}
