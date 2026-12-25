import { useState } from "react";
import { policyText, previewStyle, type Preview, type PreviewInput } from "../../api/styles";

export function StylePreview({ input, disabled }: { input: PreviewInput; disabled: boolean }) {
  const [data, show] = useState<Preview>();
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  async function preview() {
    wait(true);
    fail("");
    try {
      show(await previewStyle(input));
    } catch (error) {
      fail(error instanceof Error ? error.message : "预览失败，请刷新行情后重试。");
    } finally {
      wait(false);
    }
  }
  return (
    <div className="style-preview">
      <button
        type="button"
        className="mm-btn"
        disabled={disabled || busy}
        aria-expanded={!!data}
        onClick={() => (data ? show(undefined) : void preview())}
      >
        {busy ? "正在排名…" : data ? "收起预览" : "预览候选 · 不调用模型"}
      </button>
      {error && <p role="alert">{error}</p>}
      {data && (
        <section aria-label="策略预览">
          <strong>
            {data.day} · {policyText(data.policy)}
          </strong>
          <p>
            符合初筛 {data.policy.eligible} 只，展示前 {data.items.length} 只。盘中报价、风险复核和 AI
            决策可能改变名单。
          </p>
          {data.items.length < input.count && <p role="alert">候选不足，请减少数量或调整价格和风格。</p>}
          <div className="overflow-x-auto">
            <table>
              <thead>
                <tr>
                  {["股票", "初筛分", "质量", "成长", "价值动量", "收盘 PE", "60 日涨幅"].map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((p) => (
                  <tr key={p.symbol}>
                    <td>
                      {p.name} · {p.symbol}
                    </td>
                    <td>
                      <b>{p.score.toFixed(1)}</b>
                    </td>
                    <td>{p.signals.quality?.toFixed(1) ?? "—"}</td>
                    <td>{p.signals.growth?.toFixed(1) ?? "—"}</td>
                    <td>{p.signals.value_momentum?.toFixed(1) ?? "—"}</td>
                    <td>{p.close_pe ?? "—"}</td>
                    <td>{p.ret60 == null ? "—" : p.ret60 + "%"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>风格分按相对排名计算。— 表示未满足条件或数据缺失，动态组合中该项不加分。预览不建仓。</small>
        </section>
      )}
    </div>
  );
}
