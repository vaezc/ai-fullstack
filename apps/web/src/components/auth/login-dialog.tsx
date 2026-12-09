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
import { Field, FieldError, FieldLabel } from "@ui-sdk/react/field";
import { Input } from "@ui-sdk/react/input";
import {
  PasswordInput,
  PasswordInputControl,
  PasswordInputToggle,
} from "@ui-sdk/react/password-input";
import { formatApiError, postJsonWithLog } from "@/lib/api";
import type { PublicUser, RequestLogEntry } from "@/lib/types";

type LoginDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  apiBase: string;
  onLoggedIn: (user: PublicUser, log: RequestLogEntry) => void;
  onRequestLogged: (log: RequestLogEntry) => void;
};

export function LoginDialog({
  open,
  onOpenChange,
  apiBase,
  onLoggedIn,
  onRequestLogged,
}: LoginDialogProps) {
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
      password: String(fields.get("password") ?? ""),
    };

    inFlight.current = true;
    setBusy(true);
    setError(null);
    setLastRequestId(null);

    try {
      const { response, result, logEntry } = await postJsonWithLog({
        url: `${apiBase}/auth/login`,
        path: "/auth/login",
        body: payload,
        requestSummary: {
          email: payload.email,
          password: "[已隐藏]",
        },
      });

      if (response.ok && result.user) {
        form.reset();
        onLoggedIn(result.user, logEntry);
        onOpenChange(false);
      } else {
        onRequestLogged(logEntry);
        const retryAfter =
          response.status === 429 ? response.headers.get("Retry-After") : null;
        setError(formatApiError(result, "登录失败，请稍后重试。", retryAfter));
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
            <DialogTitle className="modal-title">账号登录</DialogTitle>
            <DialogDescription className="modal-description">
              服务端验证 Argon2 密码后签发 HttpOnly JWT Cookie。
            </DialogDescription>
          </div>
          <DialogClose className="icon-close-btn" aria-label="关闭登录弹窗" disabled={busy}>
            <span aria-hidden="true">✕</span>
          </DialogClose>
        </div>

        <form
          className="register-form"
          action={`${apiBase}/auth/login`}
          method="post"
          onSubmit={handleSubmit}
          aria-label="账号登录表单"
        >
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
            <PasswordInput required autoComplete="current-password">
              <PasswordInputControl
                minLength={1}
                maxLength={128}
                placeholder="输入账号密码"
              />
              <PasswordInputToggle aria-label="显示或隐藏登录密码">
                {(state: { visible: boolean }) => (state.visible ? "隐藏" : "显示")}
              </PasswordInputToggle>
            </PasswordInput>
            <FieldError match="valueMissing">请填写密码。</FieldError>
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
              {busy ? "正在登录…" : "登录"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
