"use client";

import { useMemo, useState } from "react";
import { Button } from "@ui-sdk/react/button";
import type {
  ActionCardWidgetSpec,
  CalculatorWidgetSpec,
  ChecklistWidgetSpec,
  ComparisonTableWidgetSpec,
  GenerativeUiWidget,
} from "@/lib/types";

type GenerativeUiRendererProps = {
  widgets: GenerativeUiWidget[];
  devMode?: boolean;
  onTriggerPrompt: (prompt: string) => void;
};

function ComparisonTableWidget({
  widget,
  devMode,
}: {
  widget: ComparisonTableWidgetSpec;
  devMode: boolean;
}) {
  const [filterText, setFilterText] = useState("");
  const visibleRows = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return widget.rows;
    return widget.rows.filter(
      (row) =>
        row.label.toLowerCase().includes(q) ||
        row.values.some((v) => v.toLowerCase().includes(q))
    );
  }, [filterText, widget.rows]);

  return (
    <section className="genui-card" aria-label={widget.title}>
      <header className="genui-head">
        <div>
          <h4 className="genui-title">{widget.title}</h4>
          {widget.subtitle && <p className="genui-subtitle">{widget.subtitle}</p>}
        </div>
        <div className="genui-badges">
          {widget._status === "streaming" && (
            <span className="streaming-tag">流式渲染中…</span>
          )}
          {devMode && <span className="model-chip">comparison_table</span>}
        </div>
      </header>
      {widget.rows.length >= 3 && (
        <div className="genui-filter-row">
          <input
            type="search"
            className="genui-filter-input"
            aria-label={`筛选 ${widget.title}`}
            placeholder="输入关键词即时筛选行…"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
          />
        </div>
      )}
      <div className="genui-table-wrap">
        <table className="genui-table">
          <thead>
            <tr>
              {widget.columns.map((col, idx) => (
                <th key={`${col}-${idx}`}>{col}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visibleRows.map((row, idx) => (
              <tr key={`${row.label}-${idx}`} className={row.highlight ? "is-highlight" : undefined}>
                <td>
                  <strong>{row.label}</strong>
                </td>
                {row.values.map((val, vIdx) => (
                  <td key={vIdx}>{val}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {widget.footnote && <p className="genui-footnote">{widget.footnote}</p>}
    </section>
  );
}

function ChecklistWidget({
  widget,
  devMode,
}: {
  widget: ChecklistWidgetSpec;
  devMode: boolean;
}) {
  // State preservation: user toggles are keyed by item.id and survive streaming patches.
  const [userOverrides, setUserOverrides] = useState<Record<string, boolean>>({});

  const checkedCount = widget.items.filter(
    (item) => userOverrides[item.id] ?? Boolean(item.checked)
  ).length;
  const totalCount = widget.items.length;
  const progressPct = totalCount > 0 ? Math.round((checkedCount / totalCount) * 100) : 0;

  return (
    <section className="genui-card" aria-label={widget.title}>
      <header className="genui-head">
        <div>
          <h4 className="genui-title">{widget.title}</h4>
          {widget.description && <p className="genui-subtitle">{widget.description}</p>}
        </div>
        <div className="genui-badges">
          <span className="rag-tag">
            已完成 {checkedCount}/{totalCount}（{progressPct}%）
          </span>
          {widget._status === "streaming" && (
            <span className="streaming-tag">流式渲染中…</span>
          )}
          {devMode && <span className="model-chip">checklist</span>}
        </div>
      </header>
      <div className="genui-progress-track" aria-hidden="true">
        <div className="genui-progress-fill" style={{ width: `${progressPct}%` }} />
      </div>
      <ul className="genui-checklist">
        {widget.items.map((item) => {
          const isChecked = userOverrides[item.id] ?? Boolean(item.checked);
          return (
            <li key={item.id} className={`genui-check-item ${isChecked ? "is-checked" : ""}`}>
              <label className="genui-check-label">
                <input
                  type="checkbox"
                  checked={isChecked}
                  onChange={(e) =>
                    setUserOverrides((prev) => ({
                      ...prev,
                      [item.id]: e.target.checked,
                    }))
                  }
                />
                <span className="genui-check-body">
                  <strong>{item.label}</strong>
                  {item.detail && <small>{item.detail}</small>}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function CalculatorWidget({
  widget,
  devMode,
  onTriggerPrompt,
}: {
  widget: CalculatorWidgetSpec;
  devMode: boolean;
  onTriggerPrompt: (prompt: string) => void;
}) {
  // State preservation: user-dragged slider/select values are never reset by incoming stream patches.
  const [userValues, setUserValues] = useState<Record<string, number>>({});

  const resolvedValues = useMemo(() => {
    const map: Record<string, number> = {};
    for (const field of widget.fields) {
      map[field.id] = userValues[field.id] ?? field.default;
    }
    return map;
  }, [userValues, widget.fields]);

  const qty = widget.formula.qty_field ? (resolvedValues[widget.formula.qty_field] ?? 1) : 1;
  const rate = widget.formula.rate_field ? (resolvedValues[widget.formula.rate_field] ?? 0) : 0;
  const baseTotal = qty * rate;
  const extraTotal = qty * (widget.formula.extra_per_unit ?? 0);
  const grandTotal = Math.round((baseTotal + extraTotal) * 100) / 100;

  function buildActionPrompt(): string {
    if (!widget.action) return "";
    let prompt = widget.action.prompt_template;
    for (const [k, v] of Object.entries(resolvedValues)) {
      prompt = prompt.replaceAll(`{${k}}`, String(v));
    }
    prompt = prompt.replaceAll("{total}", String(grandTotal));
    return prompt;
  }

  return (
    <section className="genui-card" aria-label={widget.title}>
      <header className="genui-head">
        <div>
          <h4 className="genui-title">{widget.title}</h4>
          {widget.description && <p className="genui-subtitle">{widget.description}</p>}
        </div>
        <div className="genui-badges">
          {widget._status === "streaming" && (
            <span className="streaming-tag">流式渲染中…</span>
          )}
          {devMode && <span className="model-chip">calculator</span>}
        </div>
      </header>

      <div className="genui-calc-fields">
        {widget.fields.map((field) => {
          const currentVal = resolvedValues[field.id] ?? field.default;
          if (field.kind === "select" && field.options) {
            return (
              <label key={field.id} className="genui-field">
                <span className="genui-field-label">{field.label}</span>
                <select
                  className="genui-select"
                  value={currentVal}
                  onChange={(e) =>
                    setUserValues((prev) => ({
                      ...prev,
                      [field.id]: Number(e.target.value),
                    }))
                  }
                >
                  {field.options.map((opt) => (
                    <option key={`${opt.label}-${opt.value}`} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
            );
          }

          return (
            <label key={field.id} className="genui-field">
              <div className="genui-field-head">
                <span className="genui-field-label">{field.label}</span>
                <strong className="genui-field-value">
                  {currentVal}
                  {field.unit ? ` ${field.unit}` : ""}
                </strong>
              </div>
              <input
                type="range"
                className="genui-slider"
                min={field.min ?? 1}
                max={field.max ?? 30}
                step={field.step ?? 1}
                value={currentVal}
                aria-label={field.label}
                onChange={(e) =>
                  setUserValues((prev) => ({
                    ...prev,
                    [field.id]: Number(e.target.value),
                  }))
                }
              />
            </label>
          );
        })}
      </div>

      <div className="genui-calc-summary">
        <div>
          <span className="genui-calc-label">{widget.formula.label}</span>
          {widget.formula.extra_label && (
            <small className="genui-calc-extra">{widget.formula.extra_label}</small>
          )}
        </div>
        <strong className="genui-calc-total">
          {grandTotal.toLocaleString()} {widget.currency}
        </strong>
      </div>

      {widget.action && (
        <div className="genui-actions">
          <Button
            className="primary-sm-btn"
            type="button"
            onClick={() => onTriggerPrompt(buildActionPrompt())}
          >
            {widget.action.label}
          </Button>
        </div>
      )}
    </section>
  );
}

function ActionCardWidget({
  widget,
  devMode,
  onTriggerPrompt,
}: {
  widget: ActionCardWidgetSpec;
  devMode: boolean;
  onTriggerPrompt: (prompt: string) => void;
}) {
  return (
    <section className="genui-card" aria-label={widget.title}>
      <header className="genui-head">
        <div>
          <h4 className="genui-title">{widget.title}</h4>
          {widget.description && <p className="genui-subtitle">{widget.description}</p>}
        </div>
        <div className="genui-badges">
          {widget.badge && <span className="rag-tag">{widget.badge}</span>}
          {devMode && <span className="model-chip">action_card</span>}
        </div>
      </header>
      <div className="genui-actions">
        {widget.actions.map((act, idx) => (
          <Button
            key={`${act.label}-${idx}`}
            className={act.style === "secondary" ? "secondary-sm-btn" : "primary-sm-btn"}
            type="button"
            onClick={() => onTriggerPrompt(act.prompt)}
          >
            {act.label}
          </Button>
        ))}
      </div>
    </section>
  );
}

export function GenerativeUiRenderer({
  widgets,
  devMode = false,
  onTriggerPrompt,
}: GenerativeUiRendererProps) {
  if (!widgets || widgets.length === 0) return null;

  return (
    <div className="genui-stack" role="region" aria-label="智能交互视图">
      {widgets.map((widget) => {
        switch (widget.type) {
          case "comparison_table":
            return (
              <ComparisonTableWidget
                key={widget.id}
                widget={widget}
                devMode={devMode}
              />
            );
          case "checklist":
            return (
              <ChecklistWidget
                key={widget.id}
                widget={widget}
                devMode={devMode}
              />
            );
          case "calculator":
            return (
              <CalculatorWidget
                key={widget.id}
                widget={widget}
                devMode={devMode}
                onTriggerPrompt={onTriggerPrompt}
              />
            );
          case "action_card":
            return (
              <ActionCardWidget
                key={widget.id}
                widget={widget}
                devMode={devMode}
                onTriggerPrompt={onTriggerPrompt}
              />
            );
          default:
            return null;
        }
      })}
    </div>
  );
}
