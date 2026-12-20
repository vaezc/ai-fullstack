import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { GenerativeUiRenderer } from "@/components/workspace/generative-ui-renderer";
import type { CalculatorWidgetSpec, ChecklistWidgetSpec } from "@/lib/types";

describe("GenerativeUiRenderer (OpenAI Intelligent UI Runtime)", () => {
  test("preserves local checklist state across incoming streaming ui_patch updates", () => {
    const initialWidget: ChecklistWidgetSpec = {
      id: "ui-w1",
      type: "checklist",
      title: "入职办理清单",
      _status: "streaming",
      items: [
        { id: "c1", label: "申请 VPN 权限" },
        { id: "c2", label: "绑定 MFA 令牌" },
      ],
    };

    const { rerender } = render(
      <GenerativeUiRenderer
        widgets={[initialWidget]}
        devMode={true}
        onTriggerPrompt={vi.fn()}
      />
    );

    expect(screen.getByText("流式渲染中…")).toBeTruthy();
    const firstCheckbox = screen.getByLabelText("申请 VPN 权限") as HTMLInputElement;
    fireEvent.click(firstCheckbox);
    expect(firstCheckbox.checked).toBe(true);
    expect(screen.getByText("已完成 1/2（50%）")).toBeTruthy();

    // Simulate a subsequent streaming ui_patch adding a 3rd item and completing the stream.
    const completedWidget: ChecklistWidgetSpec = {
      ...initialWidget,
      _status: "complete",
      items: [
        ...initialWidget.items,
        { id: "c3", label: "了解差旅 15 个工作日截止线" },
      ],
    };

    rerender(
      <GenerativeUiRenderer
        widgets={[completedWidget]}
        devMode={true}
        onTriggerPrompt={vi.fn()}
      />
    );

    // State preservation: user's checked item MUST remain checked after reconciliation!
    expect((screen.getByLabelText("申请 VPN 权限") as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText("已完成 1/3（33%）")).toBeTruthy();
  });

  test("recalculates travel allowance locally on slider change and triggers HITL prompt", () => {
    const onTrigger = vi.fn();
    const calcWidget: CalculatorWidgetSpec = {
      id: "ui-w2",
      type: "calculator",
      title: "差旅额度试算器",
      currency: "元",
      _status: "complete",
      fields: [
        {
          id: "days",
          label: "出差天数",
          kind: "slider",
          min: 1,
          max: 15,
          step: 1,
          default: 4,
          unit: "天",
        },
        {
          id: "rate",
          label: "城市级别",
          kind: "select",
          default: 650,
          options: [
            { label: "一线城市 (650元/晚)", value: 650 },
            { label: "新一线 (480元/晚)", value: 480 },
          ],
        },
      ],
      formula: {
        label: "预计报销上限",
        qty_field: "days",
        rate_field: "rate",
        extra_per_unit: 120,
        extra_label: "含餐补 120 元/天",
      },
      action: {
        label: "一键发起特批工单",
        prompt_template: "帮我提一个HR工单：出差 {days} 天，总额 {total} 元申请特批",
      },
    };

    render(
      <GenerativeUiRenderer
        widgets={[calcWidget]}
        devMode={false}
        onTriggerPrompt={onTrigger}
      />
    );

    // Initial: 4 * 650 + 4 * 120 = 3,080 元
    expect(screen.getByText("3,080 元")).toBeTruthy();

    // Drag slider locally to 6 days -> 6 * 650 + 6 * 120 = 4,620 元 (zero LLM round-trip)
    const slider = screen.getByLabelText("出差天数") as HTMLInputElement;
    fireEvent.change(slider, { target: { value: "6" } });
    expect(screen.getByText("4,620 元")).toBeTruthy();

    fireEvent.click(screen.getByText("一键发起特批工单"));
    expect(onTrigger).toHaveBeenCalledWith(
      "帮我提一个HR工单：出差 6 天，总额 4620 元申请特批"
    );
  });
});
