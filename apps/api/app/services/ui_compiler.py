"""Server-side Streaming Generative UI Compiler inspired by OpenAI Intelligent UI.

Key engineering properties:
1. Constrained Design System Primitives (strict whitelist: comparison_table, checklist,
   calculator, action_card) — zero raw HTML, zero eval, zero XSS surface.
2. Streaming Partial JSON Auto-Closing — incrementally closes unfinished strings/objects/arrays
   while the LLM is still streaming inside a ```ui-widget fence, emitting progressive `ui_patch`
   events before generation finishes.
3. Incremental diffing & O(Δn) cursor scanning — only emits `ui_patch` when the validated
   widget tree changes, keeping server CPU overhead minimal.
4. Graceful fallback — malformed or non-whitelisted blocks degrade cleanly to standard Markdown.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

ALLOWED_WIDGET_TYPES = frozenset(
    {"comparison_table", "checklist", "calculator", "action_card"}
)

_OPEN_FENCE = "```ui-widget"
_CLOSE_FENCE = "```"
_DANGEROUS_TAG_RE = re.compile(r"<\s*/?\s*(?:script|iframe|object|embed|style)\b[^>]*>", re.IGNORECASE)

UI_WIDGET_SYSTEM_GUIDANCE = """
当回答涉及以下四类高交互场景时，你可以在自然语言说明之后，附带一个受控声明式 UI 块（使用 ```ui-widget 代码块包裹合法 JSON，严禁输出原始 HTML）：
1. comparison_table：多维度标准对比（如一线/新一线差旅标准、紧急/普通故障 SLA）。字段：{"type":"comparison_table","title":"...","columns":["维度","方案A","方案B"],"rows":[{"label":"...","values":["...","..."],"highlight":false}]}
2. checklist：可勾选办理步骤清单（如入职配置、报销材料准备）。字段：{"type":"checklist","title":"...","items":[{"id":"1","label":"...","detail":"..."}]}
3. calculator：本地滑块试算器（如差旅住宿+餐补额度计算）。字段：{"type":"calculator","title":"...","currency":"元","fields":[{"id":"days","label":"出差天数","kind":"slider","min":1,"max":15,"step":1,"default":3,"unit":"天"},{"id":"rate","label":"城市级别","kind":"select","default":650,"options":[{"label":"一线城市 (650元/晚)","value":650},{"label":"新一线/省会 (480元/晚)","value":480}]}],"formula":{"label":"预计报销上限","qty_field":"days","rate_field":"rate","extra_per_unit":120,"extra_label":"餐补 120元/天"},"action":{"label":"一键申请特批工单","prompt_template":"帮我提一个行政/HR工单：出差 {days} 天，预计费用超出常规标准 {total} 元，申请差旅住宿特批"}}
4. action_card：带快捷操作按钮的引导卡片。字段：{"type":"action_card","title":"...","description":"...","actions":[{"label":"...","prompt":"...","style":"primary"}]}
普通问答不需要输出 ui-widget 块；每次回复最多输出 1 个 ui-widget 块。""".strip()


@dataclass(slots=True)
class UiPatch:
    widget_id: str
    status: str  # "streaming" | "complete"
    widget: dict[str, Any]


def _clean_text(value: Any, max_len: int = 240) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    cleaned = _DANGEROUS_TAG_RE.sub("", raw)
    return cleaned[:max_len]


def repair_partial_json(raw: str) -> dict[str, Any] | None:
    """Auto-close an incomplete JSON object mid-stream (LIFO bracket & string closure)."""
    text = raw.strip()
    if not text:
        return None
    start = text.find("{")
    if start == -1:
        return None
    text = text[start:]

    # Fast path when JSON is already complete.
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    # Scan character-by-character tracking string state, escapes, and container stack.
    in_string = False
    escape = False
    stack: list[str] = []
    out: list[str] = []

    for ch in text:
        out.append(ch)
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in {"}", "]"}:
            if stack and stack[-1] == ch:
                stack.pop()

    repaired = "".join(out)
    if escape and repaired.endswith("\\"):
        repaired = repaired[:-1]
    if in_string:
        repaired += '"'

    # Iteratively strip dangling tokens (trailing commas, colons, orphan keys) before closing.
    for _ in range(8):
        trimmed = repaired.rstrip()
        if trimmed.endswith(","):
            repaired = trimmed[:-1]
            continue
        if trimmed.endswith(":"):
            # Drop the incomplete `"key":` property safely.
            key_match = re.search(r',?\s*"(?:[^"\\]|\\.)*"\s*:$', trimmed)
            if key_match:
                repaired = trimmed[: key_match.start()]
                continue
            repaired = trimmed + " null"
            continue
        # Handle incomplete bare literal (e.g. `tru`, `fal`, `nul`, `-`) after a colon.
        lit_match = re.search(r":\s*(?:tru?e?|fal?s?e?|nul?l?|-)$", trimmed)
        if lit_match:
            val_part = trimmed[lit_match.start() + 1 :].strip()
            if val_part not in {"true", "false", "null"}:
                key_match = re.search(r',?\s*"(?:[^"\\]|\\.)*"\s*:\s*[^,}\]]*$', trimmed)
                if key_match:
                    repaired = trimmed[: key_match.start()]
                    continue
        # Handle dangling property name at end of object without `: value` (e.g. `{"a":1,"b"`).
        if stack and stack[-1] == "}":
            orphan_key = re.search(r',\s*"(?:[^"\\]|\\.)*"$', trimmed)
            if orphan_key:
                repaired = trimmed[: orphan_key.start()]
                continue
        break

    candidate = repaired.rstrip().rstrip(",") + "".join(reversed(stack))
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def validate_ui_widget(raw: dict[str, Any], widget_id: str) -> dict[str, Any] | None:
    """Validate and sanitize a raw dict into one of the whitelisted Generative UI primitives."""
    widget_type = str(raw.get("type") or "").strip().lower()
    if widget_type not in ALLOWED_WIDGET_TYPES:
        return None

    title = _clean_text(raw.get("title"), 100)
    if not title:
        return None

    if widget_type == "comparison_table":
        raw_cols = raw.get("columns")
        raw_rows = raw.get("rows")
        if not isinstance(raw_cols, list) or not raw_cols:
            return None
        columns = [_clean_text(c, 40) for c in raw_cols[:6] if _clean_text(c, 40)]
        if len(columns) < 2:
            return None
        rows: list[dict[str, Any]] = []
        if isinstance(raw_rows, list):
            for r in raw_rows[:12]:
                if not isinstance(r, dict):
                    continue
                label = _clean_text(r.get("label"), 60)
                vals = r.get("values")
                if not label or not isinstance(vals, list):
                    continue
                clean_vals = [_clean_text(v, 100) for v in vals[: len(columns)]]
                if clean_vals:
                    rows.append(
                        {
                            "label": label,
                            "values": clean_vals,
                            "highlight": bool(r.get("highlight", False)),
                        }
                    )
        return {
            "id": widget_id,
            "type": "comparison_table",
            "title": title,
            "subtitle": _clean_text(raw.get("subtitle"), 140) or None,
            "columns": columns,
            "rows": rows,
            "footnote": _clean_text(raw.get("footnote"), 180) or None,
        }

    if widget_type == "checklist":
        raw_items = raw.get("items")
        items: list[dict[str, Any]] = []
        if isinstance(raw_items, list):
            for idx, item in enumerate(raw_items[:15]):
                if not isinstance(item, dict):
                    continue
                label = _clean_text(item.get("label"), 120)
                if not label:
                    continue
                items.append(
                    {
                        "id": _clean_text(item.get("id") or f"item-{idx + 1}", 32),
                        "label": label,
                        "detail": _clean_text(item.get("detail"), 180) or None,
                        "checked": bool(item.get("checked", False)),
                    }
                )
        if not items:
            return None
        return {
            "id": widget_id,
            "type": "checklist",
            "title": title,
            "description": _clean_text(raw.get("description"), 180) or None,
            "items": items,
        }

    if widget_type == "calculator":
        raw_fields = raw.get("fields")
        raw_formula = raw.get("formula")
        if not isinstance(raw_fields, list) or not isinstance(raw_formula, dict):
            return None
        fields: list[dict[str, Any]] = []
        for idx, f in enumerate(raw_fields[:6]):
            if not isinstance(f, dict):
                continue
            fid = _clean_text(f.get("id") or f"f{idx + 1}", 32)
            flabel = _clean_text(f.get("label"), 60)
            kind = str(f.get("kind") or "slider").strip().lower()
            if not fid or not flabel or kind not in {"slider", "select"}:
                continue
            if kind == "slider":
                min_v = float(f.get("min", 1))
                max_v = float(f.get("max", 30))
                if max_v <= min_v:
                    max_v = min_v + 10
                step_v = max(0.5, float(f.get("step", 1)))
                default_v = float(f.get("default", min_v))
                default_v = min(max_v, max(min_v, default_v))
                fields.append(
                    {
                        "id": fid,
                        "label": flabel,
                        "kind": "slider",
                        "min": min_v,
                        "max": max_v,
                        "step": step_v,
                        "default": default_v,
                        "unit": _clean_text(f.get("unit"), 16),
                    }
                )
            else:
                raw_opts = f.get("options")
                if not isinstance(raw_opts, list) or not raw_opts:
                    continue
                options = []
                for opt in raw_opts[:8]:
                    if not isinstance(opt, dict):
                        continue
                    olabel = _clean_text(opt.get("label"), 60)
                    oval = opt.get("value")
                    if olabel and isinstance(oval, (int, float)):
                        options.append({"label": olabel, "value": float(oval)})
                if not options:
                    continue
                default_val = float(f.get("default", options[0]["value"]))
                fields.append(
                    {
                        "id": fid,
                        "label": flabel,
                        "kind": "select",
                        "default": default_val,
                        "options": options,
                    }
                )
        if not fields:
            return None

        formula = {
            "label": _clean_text(raw_formula.get("label") or "预计总额", 60),
            "qty_field": _clean_text(raw_formula.get("qty_field"), 32),
            "rate_field": _clean_text(raw_formula.get("rate_field"), 32),
            "extra_per_unit": float(raw_formula.get("extra_per_unit", 0)),
            "extra_label": _clean_text(raw_formula.get("extra_label"), 60) or None,
        }
        action_raw = raw.get("action")
        action = None
        if isinstance(action_raw, dict):
            alabel = _clean_text(action_raw.get("label"), 60)
            ptpl = _clean_text(action_raw.get("prompt_template"), 240)
            if alabel and ptpl:
                action = {"label": alabel, "prompt_template": ptpl}

        return {
            "id": widget_id,
            "type": "calculator",
            "title": title,
            "description": _clean_text(raw.get("description"), 180) or None,
            "currency": _clean_text(raw.get("currency") or "元", 12),
            "fields": fields,
            "formula": formula,
            "action": action,
        }

    if widget_type == "action_card":
        raw_actions = raw.get("actions")
        if not isinstance(raw_actions, list) or not raw_actions:
            return None
        actions = []
        for act in raw_actions[:4]:
            if not isinstance(act, dict):
                continue
            alabel = _clean_text(act.get("label"), 60)
            prompt = _clean_text(act.get("prompt"), 240)
            style = "secondary" if act.get("style") == "secondary" else "primary"
            if alabel and prompt:
                actions.append({"label": alabel, "prompt": prompt, "style": style})
        if not actions:
            return None
        return {
            "id": widget_id,
            "type": "action_card",
            "title": title,
            "description": _clean_text(raw.get("description"), 240),
            "badge": _clean_text(raw.get("badge"), 40) or None,
            "actions": actions,
        }

    return None


class StreamingUiCompiler:
    """Incremental SSE token compiler extracting ```ui-widget fences into live `UiPatch` events."""

    def __init__(self) -> None:
        self._state: str = "text"
        self._text_tail: str = ""
        self._block_buffer: str = ""
        self._widget_seq: int = 0
        self._active_widget_id: str = ""
        self._last_emitted_sig: str = ""
        self._final_widgets: list[dict[str, Any]] = []

    @property
    def widgets(self) -> list[dict[str, Any]]:
        return list(self._final_widgets)

    def feed(self, delta: str) -> tuple[str, list[UiPatch]]:
        """Process an incoming token chunk and return (clean_prose_delta, ui_patches)."""
        if not delta:
            return "", []

        emitted_text: list[str] = []
        patches: list[UiPatch] = []
        cursor = self._text_tail + delta if self._state == "text" else delta
        if self._state == "text":
            self._text_tail = ""

        while cursor:
            if self._state == "text":
                idx = cursor.find(_OPEN_FENCE)
                if idx != -1:
                    after_fence = idx + len(_OPEN_FENCE)
                    # Wait for newline after ```ui-widget if chunk ended right at fence boundary.
                    nl_idx = cursor.find("\n", after_fence)
                    if nl_idx == -1:
                        emitted_text.append(cursor[:idx])
                        self._text_tail = cursor[idx:]
                        break
                    emitted_text.append(cursor[:idx])
                    self._state = "ui_block"
                    self._widget_seq += 1
                    self._active_widget_id = f"ui-w{self._widget_seq}"
                    self._block_buffer = ""
                    self._last_emitted_sig = ""
                    cursor = cursor[nl_idx + 1 :]
                    continue

                # Hold back potential partial opening fence prefix (e.g. "```ui-wi").
                hold = 0
                max_check = min(len(cursor), len(_OPEN_FENCE) - 1)
                for length in range(max_check, 0, -1):
                    if _OPEN_FENCE.startswith(cursor[-length:]):
                        hold = length
                        break
                if hold > 0:
                    emitted_text.append(cursor[:-hold])
                    self._text_tail = cursor[-hold:]
                else:
                    emitted_text.append(cursor)
                break

            # Inside ui_block state: check for closing ``` fence.
            self._block_buffer += cursor
            cursor = ""
            close_match = re.search(r"(?:^|\n)```(?:\s*\n|\s*$)", self._block_buffer)
            if close_match:
                json_part = self._block_buffer[: close_match.start()]
                trailing = self._block_buffer[close_match.end() :]
                parsed = repair_partial_json(json_part)
                validated = (
                    validate_ui_widget(parsed, self._active_widget_id)
                    if parsed is not None
                    else None
                )
                if validated is not None:
                    self._final_widgets.append(validated)
                    patches.append(
                        UiPatch(
                            widget_id=self._active_widget_id,
                            status="complete",
                            widget=validated,
                        )
                    )
                else:
                    # Graceful degradation: emit invalid block back as Markdown.
                    emitted_text.append(f"\n{_OPEN_FENCE}\n{json_part}\n```\n")
                self._state = "text"
                self._block_buffer = ""
                self._last_emitted_sig = ""
                cursor = trailing
                continue

            # Still streaming inside ```ui-widget: attempt partial JSON auto-closing.
            parsed_partial = repair_partial_json(self._block_buffer)
            if parsed_partial is not None:
                validated_partial = validate_ui_widget(parsed_partial, self._active_widget_id)
                if validated_partial is not None:
                    sig = json.dumps(validated_partial, sort_keys=True, ensure_ascii=False)
                    if sig != self._last_emitted_sig:
                        self._last_emitted_sig = sig
                        patches.append(
                            UiPatch(
                                widget_id=self._active_widget_id,
                                status="streaming",
                                widget=validated_partial,
                            )
                        )

        return "".join(emitted_text), patches

    def finalize(self) -> tuple[str, list[UiPatch]]:
        """Flush buffered text or finalize an unclosed ui-widget block at end-of-stream."""
        emitted_text = ""
        patches: list[UiPatch] = []

        if self._state == "text" and self._text_tail:
            emitted_text = self._text_tail
            self._text_tail = ""
        elif self._state == "ui_block":
            parsed = repair_partial_json(self._block_buffer)
            validated = (
                validate_ui_widget(parsed, self._active_widget_id)
                if parsed is not None
                else None
            )
            if validated is not None:
                self._final_widgets.append(validated)
                patches.append(
                    UiPatch(
                        widget_id=self._active_widget_id,
                        status="complete",
                        widget=validated,
                    )
                )
            elif self._block_buffer.strip():
                emitted_text = f"\n{_OPEN_FENCE}\n{self._block_buffer}"
            self._state = "text"
            self._block_buffer = ""

        return emitted_text, patches


def maybe_build_demo_ui_widget_block(user_prompt: str) -> str:
    """Return a constrained ```ui-widget block in local mock mode for realistic interactive demos."""
    text = user_prompt.strip().lower()
    if any(kw in text for kw in ("差旅", "出差", "报销", "住宿")):
        spec = {
            "type": "calculator",
            "title": "差旅住宿与餐补额度试算器",
            "description": "根据 2026 版差旅制度实时试算报销上限（端侧本地计算，无需再次请求大模型）",
            "currency": "元",
            "fields": [
                {
                    "id": "days",
                    "label": "出差天数",
                    "kind": "slider",
                    "min": 1,
                    "max": 15,
                    "step": 1,
                    "default": 4,
                    "unit": "天",
                },
                {
                    "id": "rate",
                    "label": "出差城市级别",
                    "kind": "select",
                    "default": 650,
                    "options": [
                        {"label": "一线城市（北上广深 · 650 元/晚）", "value": 650},
                        {"label": "新一线及省会（480 元/晚）", "value": 480},
                        {"label": "其他城市（380 元/晚）", "value": 380},
                    ],
                },
            ],
            "formula": {
                "label": "合计报销上限（住宿 + 餐补）",
                "qty_field": "days",
                "rate_field": "rate",
                "extra_per_unit": 120,
                "extra_label": "含定额餐补 120 元/天",
            },
            "action": {
                "label": "超标？一键发起差旅特批工单",
                "prompt_template": "帮我提一个HR工单：出差 {days} 天，预计报销总额超过常规上限 {total} 元，申请差旅住宿特批",
            },
        }
        return f"\n\n```ui-widget\n{json.dumps(spec, ensure_ascii=False)}\n```"

    if any(kw in text for kw in ("sla", "对比", "故障响应")):
        spec = {
            "type": "comparison_table",
            "title": "企业 IT 故障响应 SLA 对比",
            "subtitle": "依据《企业 IT 服务与账号权限管理规范（2026 版）》",
            "columns": ["故障级别", "响应时限", "解决/替代方案"],
            "rows": [
                {"label": "紧急故障（蓝屏/无法开机/锁号）", "values": ["30 分钟内", "2 小时内提供替代方案"], "highlight": True},
                {"label": "普通故障（外设/软件/打印机）", "values": ["4 个工作小时内", "1 个工作日内解决"], "highlight": False},
                {"label": "VPN 权限开通（研发/运维）", "values": ["默认免主管审批", "4 个工作小时内开通"], "highlight": False},
            ],
            "footnote": "付费商业软件单价超过 2000 元/年需部门总监审批。",
        }
        return f"\n\n```ui-widget\n{json.dumps(spec, ensure_ascii=False)}\n```"

    if any(kw in text for kw in ("清单", "checklist", "入职")):
        spec = {
            "type": "checklist",
            "title": "新员工 IT 与差旅权限办理清单",
            "description": "勾选状态保存在当前对话运行时中，流式生成不会重置你的操作。",
            "items": [
                {"id": "c1", "label": "申请公司 VPN 远程接入权限", "detail": "研发/运维岗位 4 小时内自动开通"},
                {"id": "c2", "label": "绑定 MFA 双因素动态令牌", "detail": "严禁外借，连续 90 天未用自动回收"},
                {"id": "c3", "label": "确认付费商业软件采购预算", "detail": "单价超 2000 元/年需部门总监审批"},
                {"id": "c4", "label": "了解差旅报销 15 个工作日截止线", "detail": "逾期需财务与 HR 联合特批"},
            ],
        }
        return f"\n\n```ui-widget\n{json.dumps(spec, ensure_ascii=False)}\n```"

    return ""
