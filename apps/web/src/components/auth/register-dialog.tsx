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
import { formatApiError, postJsonWithLog } from "@/lib/api";
import type { PublicUser, RequestLogEntry } from "@/lib/types";

type RegisterDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  apiBase: string;
  inviteCodeRequired?: boolean;
  onRegistered: (user: PublicUser, log: RequestLogEntry) => void;
  onRequestLogged: (log: RequestLogEntry) => void;
};

export function RegisterDialog({
  open,
  onOpenChange,
  apiBase,
  inviteCodeRequired = false,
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
    const inviteCode = String(fields.get("invite_code") ?? "").trim();
    const role = String(fields.get("role") ?? "employee").trim() || "employee";
    const payload: Record<string, string> = {
      email: String(fields.get("email") ?? "").trim(),
      display_name: String(fields.get("display_name") ?? "").trim(),
      password: String(fields.get("password") ?? ""),
      role,
    };
    if (inviteCodeRequired) {
      payload.invite_code = inviteCode;
    }

    inFlight.current = true;
    setBusy(true);
    setError(null);
    setLastRequestId(null);

    try {
      const requestSummary: Record<string, string> = {
        email: payload.email,
        display_name: payload.display_name,
        password: "[已隐藏]",
      };
      if (inviteCodeRequired) {
        requestSummary.invite_code = "[已隐藏]";
      }
      const { response, result, logEntry } = await postJsonWithLog({
        url: `${apiBase}/users`,
        path: "/users",
        body: payload,
        requestSummary,
      });

      if (response.status === 201 && result.user) {
        form.reset();
        onRegistered(result.user, logEntry);
        onOpenChange(false);
      } else {
        onRequestLogged(logEntry);
        setError(formatApiError(result, "创建失败，请稍后重试。"));
        setLastRequestId(result.request_id ?? null);
      }
    } catch {
      setError("无法连接服务器，请稍后重试。");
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
              创建账号以保存你的对话历史、个人知识库与偏好记忆。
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
            <FieldDescription>8–128 个字符，建议使用字母与数字组合。</FieldDescription>
            <PasswordInput required autoComplete="new-password">
              <PasswordInputControl
                minLength={8}
                maxLength={128}
                pattern="[\s\S]{8,128}"
                placeholder="设置密码（至少 8 位）"
              />
              <PasswordInputToggle aria-label="显示或隐藏密码" />
            </PasswordInput>
            <FieldError match="valueMissing">请填写密码。</FieldError>
            <FieldError match="patternMismatch">密码需要 8–128 个字符。</FieldError>
          </Field>

          <Field name="role" disabled={busy}>
            <FieldLabel>账号身份</FieldLabel>
            <FieldDescription>
              普通员工可提交与跟踪工单；审批人可审批并受理他人提交的工单（遵守职责分离，不可自审）。
            </FieldDescription>
            <select
              name="role"
              defaultValue="employee"
              className="dialog-select"
              disabled={busy}
            >
              <option value="employee">普通员工（提单与自助服务）</option>
              <option value="approver">审批人 / IT·HR 服务台（审批与受理）</option>
            </select>
          </Field>

          {inviteCodeRequired && (
            <Field name="invite_code" disabled={busy}>
              <FieldLabel>邀请码</FieldLabel>
              <FieldDescription>演示站已开启邀请注册，请输入管理员提供的邀请码。</FieldDescription>
              <Input
                required
                maxLength={128}
                pattern=".*\S.*"
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                placeholder="请输入邀请码"
              />
              <FieldError match="valueMissing">请填写邀请码。</FieldError>
              <FieldError match="patternMismatch">邀请码不能只有空格。</FieldError>
            </Field>
          )}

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
