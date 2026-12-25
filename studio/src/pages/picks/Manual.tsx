import { useState } from "react";
import { useTradingFees } from "../../components/TradingFees";
import { manual, match } from "../../api/picks";
import type { Screen, Instrument } from "../../api/picks";

type Props = { screen: Screen; disabled: boolean; opened: (id: string) => void };

export function Manual({ screen, disabled, opened }: Props) {
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState<Instrument[]>([]);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const { fees, fields } = useTradingFees(sending || disabled);
  const [watch, setWatch] = useState(false);
  const options = search.trim()
    ? match(screen.directory, search)
    : watch
      ? screen.watch.filter((p) => p.available)
      : screen.picks;
  function toggle(item: Instrument) {
    setError("");
    setChosen((current) =>
      current.some((p) => p.symbol === item.symbol)
        ? current.filter((p) => p.symbol !== item.symbol)
        : [...current, item],
    );
  }
  async function buy() {
    if (sending || disabled || !fees || !chosen.length) return;
    setSending(true);
    setError("");
    try {
      const result = await manual(
        screen.snapshot,
        chosen.map((p) => p.symbol),
        fees,
      );
      opened(result.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  }
  return (
    <section className="manual-basket">
      <div className="basket-bar">
        <strong>自己选股 · 盘中模拟买入</strong>
        <input
          disabled={sending}
          aria-label="搜索模拟买入股票"
          placeholder="搜索沪深 300 名称或代码"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button
          className="mm-btn"
          disabled={sending}
          onClick={() => {
            setWatch(!watch);
            setSearch("");
          }}
        >
          {watch ? "从候选股挑选" : "从我的自选挑选"}
        </button>
      </div>
      <div className="basket-bar">
        {options.slice(0, 10).map((item) => {
          const picked = chosen.some((p) => p.symbol === item.symbol);
          return (
            <button
              className="mm-btn"
              title={item.symbol}
              aria-pressed={picked}
              disabled={sending || (!picked && chosen.length === 10)}
              key={item.symbol}
              onClick={() => toggle(item)}
            >
              {picked ? "✓ " : "＋ "}
              {item.name}
            </button>
          );
        })}
        {!options.length && <small>暂无可选股票，可输入股票代码或名称查找。</small>}
      </div>
      {fields}
      <div className="basket-bar">
        {chosen.map((p) => (
          <button className="mm-btn chosen" disabled={sending} key={p.symbol} onClick={() => toggle(p)}>
            {p.name} {p.symbol} ×
          </button>
        ))}
        <button
          className="mm-btn mm-btn--primary"
          disabled={disabled || sending || !fees || !chosen.length}
          onClick={buy}
        >
          {sending ? "正在获取报价…" : "新建账户并按现价买入（" + chosen.length + "/10）"}
        </button>
      </div>
      <small>
        每次新建 1 万元模拟账户，按所选数量平分预算，每 100 股一手。使用 90 秒内报价，滑点 0.05%。不调用
        AI，不使用上方自动选股限价。
      </small>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
