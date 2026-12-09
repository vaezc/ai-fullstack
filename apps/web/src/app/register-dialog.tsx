"use client";

import { useRef, useState, type FormEvent } from "react";
import { Button } from "@ui-sdk/react/button";
import {
  Dialog,
  DialogBackdrop,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@ui-sdk/react/dialog";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@ui-sdk/react/field";
import { Input } from "@ui-sdk/react/input";
import {
  PasswordInput,
  PasswordInputControl,
  PasswordInputToggle,
} from "@ui-sdk/react/password-input";
import type { ApiResult, PublicUser, RequestLogEntry } from "./types";

type RegisterDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  apiBase: string;
  onRegistered: (user: PublicUser, log: RequestLogEntry) => void;
  onRequestLogged: (log: RequestLogEntry) => void;
};

function createLogId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `log-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function formatErrorMessage(result: ApiResult): string {
  const detail = result.detail;
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => `${String(item.loc.at(-1) ?? "参数")}：${item.msg}`)
      .join("；");
  }
  return "创建失败，请稍后重试。";
}

export function RegisterDialog({
  open,
  onOpenChange,
  apiBase,
  onRegistered,
  onRequestLogged,
}: RegisterDialogProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastRequestId, setLastRequestId] = useState<string | null>(null);
  const inFlight = useRef(false);

  function handleOpenChange(
    nextOpen: boolean,
    details?: { cancel?: () => void }
  ) {
    if (!nextOpen && inFlight.current) {
      details?.cancel?.();
      return;
    }
    if (!nextOpen) {
      setError(null);
      setLastRequestId(null);
    }
    onOpenChange(nextOpen);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current) return;

    const form = event.currentTarget;
    const fields = new FormData(form);
    const payload = {
      email: String(fields.get("email") ?? "").trim(),
      display_name: String(fields.get("display_name") ?? "").trim(),
      password: String(fields.get("password") ?? ""),
    };

    inFlight.current = true;
    setBusy(true);
    setError(null);
    setLastRequestId(null);
    const started = performance.now();

    try {
      const response = await fetch(`${apiBase}/users`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result: ApiResult = await response.json();
      const durationMs = Math.round(performance.now() - started);

      const logEntry: RequestLogEntry = {
        id: createLogId(),
        method: "POST",
        path: "/users",
        status: response.status,
        durationMs,
        timestamp: new Date().toISOString(),
        requestSummary: {
          email: payload.email,
          display_name: payload.display_name,
          password: "[已隐藏]",
        },
        result,
      };

      if (response.status === 201 && result.user) {
        form.reset();
        onRegistered(result.user, logEntry);
        onOpenChange(false);
      } else {
        onRequestLogged(logEntry);
        setError(formatErrorMessage(result));
        setLastRequestId(result.request_id ?? null);
      }
    } catch {
      setError("无法连接后端或读取响应，请确认 API 已启动后重试。");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} dismissible={!busy}>
      <DialogBackdrop className="modal-backdrop" />
      <DialogContent className="modal-content register-modal" aria-busy={busy}>
        <div className="modal-header">
          <div>
            <DialogTitle className="modal-title">注册新账号</DialogTitle>
            <DialogDescription className="modal-description">
              账号信息将写入本地 PostgreSQL，密码经 Argon2 哈希后存储。
            </DialogDescription>
          </div>
          <DialogClose className="icon-close-btn" aria-label="关闭注册弹窗" disabled={busy}>
            <span aria-hidden="true">✕</span>
          </DialogClose>
        </div>

        <form
          className="register-form"
          action={`${apiBase}/users`}
          method="post"
          onSubmit={handleSubmit}
          aria-label="账号注册表单"
        >
          <Field name="display_name" disabled={busy}>
            <FieldLabel>昵称</FieldLabel>
            <Input
              required
              maxLength={100}
              pattern=".*\S.*"
              autoComplete="nickname"
              placeholder="怎么称呼你？"
            />
            <FieldError match="valueMissing">请填写昵称。</FieldError>
            <FieldError match="patternMismatch">昵称不能只有空格。</FieldError>
          </Field>

          <Field name="email" disabled={busy}>
            <FieldLabel>邮箱</FieldLabel>
            <Input
              type="email"
              required
              maxLength={255}
              autoComplete="email"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              placeholder="you@example.com"
            />
            <FieldError match="valueMissing">请填写邮箱。</FieldError>
            <FieldError match="typeMismatch">请输入有效的邮箱地址。</FieldError>
          </Field>

          <Field name="password" disabled={busy}>
            <FieldLabel>密码</FieldLabel>
            <FieldDescription>8–128 个字符，请使用本地测试专用密码。</FieldDescription>
            <PasswordInput required autoComplete="new-password">
              <PasswordInputControl
                minLength={8}
                maxLength={128}
                pattern="[\s\S]{8,128}"
                placeholder="设置密码（至少 8 位）"
              />
              <PasswordInputToggle aria-label="显示或隐藏密码">
                {(state: { visible: boolean }) => (state.visible ? "隐藏" : "显示")}
              </PasswordInputToggle>
            </PasswordInput>
            <FieldError match="valueMissing">请填写密码。</FieldError>
            <FieldError match="patternMismatch">密码需要 8–128 个字符。</FieldError>
          </Field>

          {error && (
            <div className="dialog-alert" role="alert">
              <p>{error}</p>
              {lastRequestId && (
                <p className="dialog-alert-meta">
                  请求编号：<code>{lastRequestId}</code>
                </p>
              )}
            </div>
          )}

          <div className="modal-actions">
            <DialogClose className="secondary-btn" disabled={busy}>
              取消
            </DialogClose>
            <Button className="primary-btn" type="submit" disabled={busy}>
              {busy ? "正在创建…" : "创建账号"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
