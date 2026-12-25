import { useState } from "react";
import { defaultFees, feeLabel, parseFees } from "../api/fees";
import "./tradingFees.css";

const inputs = [
  ["buy", "买入费率", "%"],
  ["sell", "卖出费率", "%"],
  ["minimum", "每笔最低", "元"],
] as const;

export function useTradingFees(disabled = false) {
  const [draft, setDraft] = useState(defaultFees);
  const fees = parseFees(draft);
  const fields = (
    <details className="trading-fees">
      <summary>设置手续费　{fees ? feeLabel(fees) : "请检查费率和最低费用"}</summary>
      <div>
        {inputs.map(([key, label, unit]) => (
          <label key={key}>
            {label}
            <input
              type="text"
              inputMode="decimal"
              disabled={disabled}
              value={draft[key]}
              onChange={(event) => setDraft({ ...draft, [key]: event.target.value.trim() })}
            />
            {unit}
          </label>
        ))}
      </div>
      <small>按成交金额计费，买卖分别扣除，未成交不收费。填 0.025 表示万分之二点五。每笔最低填 0 表示不设下限。</small>
      {!fees && (
        <p role="alert">费率请输入 0 至 1 之间的百分数，最多四位小数。最低费用为 0 至 1000 元，最多两位小数。</p>
      )}
    </details>
  );
  return { fees, fields };
}
