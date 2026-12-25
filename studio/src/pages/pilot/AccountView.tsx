import { useTradingFees } from "../../components/TradingFees";
import { feeLabel } from "../../api/fees";
import { Portfolio } from "./Portfolio";
import { factors } from "../../api/picks";
import { useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { t } from "../../i18n";
import * as pilot from "../../api/pilot";
import type { Account, Action, Finished } from "../../api/pilot";
import { money, pct } from "../../api/pilot";
import { CurveOverlay } from "../../components/widgets";
import { saveText } from "../../api/download";

const states = { active: t("模拟中"), paused: t("已暂停"), archived: t("已归档") };
const perShare = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY", maximumFractionDigits: 6 });

const fields = [
  ["capital", t("初始资金（元）"), 10000, 100000000, 10000],
  ["size", t("持仓上限"), 1, 30, 10],
  ["stop_pct", t("暂停回撤（%）"), 1, 60, 15],
  ["slip_bps", t("滑点（bp）"), 0, 100, 5],
  ["limit_pct", t("涨跌限制（%）"), 5, 30, 10],
] as const;

export function OpenBook({
  jobs,
  initial,
  submit,
}: {
  jobs: Finished[];
  initial: string;
  submit: (config: pilot.Config) => void;
}) {
  const [start, setStart] = useState<"replay" | "forward">("replay");
  const { fees, fields: feeFields } = useTradingFees();
  if (!jobs.length)
    return (
      <Link className="mm-btn" to="/loop">
        {t("先完成一项自主研究")} →
      </Link>
    );
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!fees) return;
    const values = new FormData(event.currentTarget);
    const num = (key: string) => Number(values.get(key));
    submit({
      job: String(values.get("job")),
      start,
      capital: num("capital"),
      size: num("size"),
      stop_pct: num("stop_pct"),
      ...fees,
      slip_bps: num("slip_bps"),
      limit_pct: num("limit_pct"),
      auto: values.has("auto"),
    });
  }
  return (
    <form className="space-y-3" onSubmit={onSubmit}>
      <p className="lab-verdict">
        这里的 V1、V2
        表示同一次研究中试过的不同规则。系统先选出研究期表现较好的版本，再用没参与调参的历史行情检验。完成检验也可能亏损。在「智能选股」页可直接用
        AI 选股，无需选版本。
      </p>
      <div className="pv-grid">
        <label className="pv-wide">
          {t("选择已做过历史检验的策略版本")}
          <select name="job" defaultValue={initial || jobs[0]?.id}>
            {jobs.map((j) => (
              <option key={j.id} value={j.id}>
                {j.universe.toUpperCase()} · V{j.best} · {j.label} · {j.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("起点")}
          <select value={start} onChange={(e) => setStart(e.target.value as typeof start)}>
            <option value="replay">{t("回放预留的历史行情")}</option>
            <option value="forward">{t("从最新交易日开始跟踪")}</option>
          </select>
        </label>
        {fields.map(([key, label, min, max, value]) => (
          <label key={key}>
            {label}
            <input name={key} required type="number" min={min} max={max} defaultValue={value} />
          </label>
        ))}
      </div>
      {feeFields}
      <div className="team-meta">
        <label>
          <input name="auto" type="checkbox" /> {t("追平后自动跟踪新快照")}
        </label>
        <button className="mm-btn mm-btn--primary" disabled={!fees}>
          {t("创建模拟账户")} →
        </button>
      </div>
      <small>
        {t(
          "按上个交易日信号选股，下一收盘价模拟成交，保留仍入选的持仓。以复权价格和 100 股一手近似，涨跌限制为统一假设。",
        )}
      </small>
    </form>
  );
}

export function Ledger({ book }: { book: Account }) {
  const [orders, setOrders] = useState(false);
  const [page, setPage] = useState(0);
  const positions = Object.entries(book.positions);
  const names = new Map(book.selection?.items.map((item) => [item.symbol, item.name]));
  const spot = !!book.entered_at;
  const adjusted = book.selection && !spot;
  const capped = adjusted && book.selection?.max_price_fen;
  const rows = book.orders
    .slice()
    .reverse()
    .slice(page * 20, (page + 1) * 20);
  return (
    <section className="lab-card space-y-3">
      <div className="team-meta">
        <div className="team-mode">
          <button aria-pressed={!orders} onClick={() => setOrders(false)}>
            {t("持仓")} · {positions.length}
          </button>
          <button aria-pressed={orders} onClick={() => setOrders(true)}>
            {t("委托流水")} · {book.order_count}
          </button>
        </div>
        <small>
          {t("未成交")} {book.blocked}
        </small>
        <button
          className="mm-btn"
          onClick={() => saveText(JSON.stringify(book, null, 2), "paper-" + book.id + ".json")}
        >
          {t("导出账本")}
        </button>
      </div>
      <div className="overflow-x-auto">
        <table className="team-table loop-table">
          {orders ? (
            <>
              <thead>
                <tr>
                  {[
                    t("日期"),
                    t("代码"),
                    t("方向"),
                    ...(spot ? ["报价时间", "市场报价"] : capped ? ["每股价格（含滑点）"] : []),
                    adjusted ? "复权份额" : t("数量"),
                    adjusted ? "复权成交价" : t("成交价"),
                    t("手续费"),
                    t("结果"),
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((o, i) => (
                  <tr key={i}>
                    <td>{o.date}</td>
                    <td>{o.symbol}</td>
                    <td>{o.side === "buy" ? t("买入") : t("卖出")}</td>
                    {spot ? (
                      <>
                        <td>{o.quote_at?.slice(11, 19) ?? "—"}</td>
                        <td>{o.quote_fen ? perShare.format(o.quote_fen / 100) : "—"}</td>
                      </>
                    ) : capped ? (
                      <td>
                        {o.quote_fen != null
                          ? perShare.format((o.quote_fen / 100) * (1 - book.config.slip_bps / 10000))
                          : o.close_fen == null
                            ? "—"
                            : perShare.format((o.close_fen * (10000 + book.config.slip_bps)) / 1000000)}
                      </td>
                    ) : null}
                    <td>{o.units}</td>
                    <td>{o.price?.toFixed(3) ?? "—"}</td>
                    <td>{money(o.fee)}</td>
                    <td>{o.reason || (o.realized != null ? "已实现 ¥" + money(o.realized) : t("已成交"))}</td>
                  </tr>
                ))}
              </tbody>
            </>
          ) : (
            <>
              <thead>
                <tr>
                  {[
                    book.selection ? "股票" : t("代码"),
                    ...(spot
                      ? ["股数", "每股成本", "估值单价"]
                      : adjusted
                        ? ["复权份额", "每份成本", "复权收盘价"]
                        : [t("数量"), t("单位成本"), t("收盘价")]),
                    t("持仓市值"),
                    "浮动盈亏（元）",
                    "浮动收益率",
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {positions.map(([symbol, p]) => {
                  const mark = book.estimate?.marks[symbol] ?? p.mark;
                  return (
                    <tr key={symbol}>
                      <td>
                        {names.get(symbol) && names.get(symbol) !== symbol && <strong>{names.get(symbol)} </strong>}
                        {symbol}
                      </td>
                      <td>{adjusted ? p.units.toFixed(3) : p.units}</td>
                      <td>{p.cost.toFixed(3)}</td>
                      <td>
                        {mark.toFixed(3)} {p.stale && t("沿用前值")}
                      </td>
                      <td>{money(p.units * mark)}</td>
                      <td>{money(p.units * (mark - p.cost))}</td>
                      <td>{pct(mark / p.cost - 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </>
          )}
        </table>
      </div>
      {!(orders ? rows.length : positions.length) && (
        <small>
          {book.selection
            ? book.order_count
              ? "暂无持仓，请查看委托流水。"
              : "尚未建仓。"
            : t("暂无记录。推进一个交易日后查看。")}
        </small>
      )}
      {orders && book.order_count > 20 && (
        <div className="team-meta">
          <button className="mm-btn" disabled={!page} onClick={() => setPage(page - 1)}>
            ←
          </button>
          {page + 1} / {Math.ceil(book.order_count / 20)}
          <button className="mm-btn" disabled={(page + 1) * 20 >= book.order_count} onClick={() => setPage(page + 1)}>
            →
          </button>
        </div>
      )}
    </section>
  );
}

export function AccountOverview({ book }: { book: Account }) {
  const point = book.curve[book.curve.length - 1];
  const equity =
    book.estimate?.equity ?? book.cash + Object.values(book.positions).reduce((sum, p) => sum + p.mark * p.units, 0);
  // Cash already reflects every fee paid. Don't deduct the fee total again.
  const profit = equity - book.config.capital;
  const sign = profit >= 0.005 ? "+" : profit <= -0.005 ? "-" : "";
  const result = sign === "+" ? "gain" : sign === "-" ? "loss" : undefined;
  const stats = [
    { label: t("总资产"), value: "¥" + money(equity) },
    { label: t("累计收益"), value: sign + "¥" + money(Math.abs(profit)), result },
    { label: t("累计收益率"), value: pct(profit / book.config.capital), result },
    { label: t("累计手续费"), value: "¥" + money(book.fees) },
    { label: t("可用现金"), value: "¥" + money(book.cash) },
    { label: t("收盘回撤"), value: pct(point.drawdown) },
  ];
  return (
    <section className="lab-card space-y-2" aria-label="账户概览">
      <div className="pv-stats">
        {stats.map(({ label, value, result }) => (
          <div key={label}>
            <small>{label}</small>
            <strong data-result={result}>{value}</strong>
          </div>
        ))}
      </div>
      <small>
        {book.estimate ? book.estimate.note + " · " : ""}
        累计收益为总资产减本金，已扣成交手续费。收益曲线和回撤按收盘结算。
      </small>
      <small>本账户手续费 · {feeLabel(book.config)}</small>
    </section>
  );
}

export function BookView({
  book,
  select,
  sell,
  act,
}: {
  book: Account;
  select: (uid: string) => void;
  sell: (symbol: string) => void;
  act: (action: Action, sessions?: number) => void;
}) {
  const held = Object.keys(book.positions).length;
  const manual = book.selection?.mode === "manual";
  const pending = book.selection && !book.order_count;
  const series = useMemo(
    () => [
      { name: t("账户净值"), points: pilot.unitCurve(book, "equity"), bold: true },
      { name: t("股票池等权基准"), points: pilot.unitCurve(book, "benchmark"), dashed: true },
    ],
    [book],
  );
  const archived = book.status === "archived";
  return (
    <>
      <section className="lab-card space-y-3">
        <div className="team-meta">
          <h2>{book.label}</h2>
          <span className="loop-badge" data-status={book.status}>
            {states[book.status]} · 已结算至 {book.asof}
          </span>
        </div>
        {book.selection && (
          <section className="space-y-2">
            <h3>
              {manual ? "手动选股" : book.selection.model ? "AI 模型 · " + book.selection.model : "本地规则"}　已持有{" "}
              {held} / {book.selection.items.length} 只
            </h3>
            <div className="team-meta">
              <small>
                选股数据截至 {book.selection.date}。
                {!manual && (
                  <>
                    候选共 {book.selection.pool} 只，财报期 {book.selection.period}。
                  </>
                )}
                {book.selection.max_price_fen
                  ? "每股上限 " + (book.selection.max_price_fen / 100).toFixed(2) + " 元，含滑点。"
                  : ""}
                {book.entered_at
                  ? "已于 " +
                    book.entered_at.slice(0, 19).replace("T", " ") +
                    " 按盘中报价尝试建仓。未成交部分保留现金。"
                  : pending
                    ? book.selection.execution === "now"
                      ? "暂未成交，请在盘中手动重试。"
                      : "等待下一交易日收盘建仓，也可改为按现价买入。"
                    : "已按收盘价尝试建仓，按复权份额跟踪。"}
                名单固定，不自动换股。
              </small>
              {pending && book.status === "active" && (
                <button className="mm-btn mm-btn--primary" onClick={() => act("enter")}>
                  按现价建仓 · 不重新选股
                </button>
              )}
            </div>
            {book.selection.entry_error && <p role="alert">{book.selection.entry_error}</p>}
            <Portfolio book={book} select={select} sell={sell} />
            <details>
              <summary>选股排名与成交明细</summary>
              <div className="overflow-x-auto">
                <table className="team-table loop-table">
                  <thead>
                    <tr>
                      <th>股票</th>
                      <th>行业</th>
                      <th>选股日收盘价</th>
                      {!manual && (
                        <>
                          <th>规则得分</th>
                          <th>选中侧重</th>
                        </>
                      )}
                      {book.entered_at && <th>模拟成交价</th>}
                      <th>模拟状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {book.selection.items.map((p) => (
                      <tr key={p.symbol}>
                        <td>
                          {p.name}　{p.symbol}
                        </td>
                        <td>{p.industry}</td>
                        <td>{p.close_fen == null ? "—" : "¥" + (p.close_fen / 100).toFixed(2)}</td>
                        {!manual && (
                          <>
                            <td>{p.score?.toFixed(1)}</td>
                            <td>
                              {p.focus && factors[p.focus]} {p.focus && p.breakdown?.[p.focus]?.toFixed(1)}
                            </td>
                          </>
                        )}
                        {book.entered_at && (
                          <td>{book.orders.find((o) => o.symbol === p.symbol)?.price?.toFixed(4) ?? "—"}</td>
                        )}
                        <td>
                          {book.positions[p.symbol]
                            ? "已持有"
                            : book.orders.some((o) => o.symbol === p.symbol && o.side === "sell")
                              ? "已卖出"
                              : book.orders.find((o) => o.symbol === p.symbol)?.reason || "等待建仓"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </section>
        )}
        {book.alerts.length > 0 && (
          <p className="lab-verdict" data-warning="true">
            {book.alerts.at(-1)?.date}　{book.alerts.at(-1)?.message}
          </p>
        )}
        {book.curve.length > 1 ? (
          <CurveOverlay series={series} height={245} label={t("账户净值")} />
        ) : (
          <p className="lab-verdict">
            {book.entered_at
              ? "首个收盘快照更新后显示收益曲线。"
              : book.remaining
                ? t("已建立现金账户。请选择推进天数。")
                : t("已到最新交易日，等待新快照。")}
          </p>
        )}
        <div className="team-meta">
          <small>
            {t("剩余 {0} 个交易日", [book.remaining])} · {t("回撤上限")} {book.config.stop_pct}%
          </small>
          {!archived && (
            <div className="flex flex-wrap gap-2">
              {book.status === "active" &&
                (book.remaining > 0 ? (
                  [1, 5, 20].map((n) => (
                    <button className="mm-btn" key={n} disabled={book.remaining < n} onClick={() => act("advance", n)}>
                      +{n} {t("日")}
                    </button>
                  ))
                ) : (
                  <button className="mm-btn" onClick={() => act("sync")}>
                    {t("接续新快照")}
                  </button>
                ))}
              <button
                className="mm-btn mm-btn--primary"
                onClick={() => act(book.status === "active" ? "pause" : "resume")}
              >
                {book.status === "active" ? t("暂停") : t("恢复模拟")}
              </button>
            </div>
          )}
        </div>
        <details>
          <summary>{t("模拟参数与告警记录")}</summary>
          <p>
            {book.config.job} · V{book.version} · {book.config.auto ? t("自动跟踪") : t("手动推进")}
          </p>
          <p>手续费 · {feeLabel(book.config)}</p>
          <p>{fields.map(([k, label]) => label + " " + book.config[k]).join(" · ")}</p>
          {book.alerts.map((a, i) => (
            <p key={i}>
              {a.date}　{a.message}
            </p>
          ))}
          {book.status === "paused" && (
            <button className="mm-btn" onClick={() => act("archive")}>
              {t("永久归档此模拟账户")}
            </button>
          )}
        </details>
      </section>
    </>
  );
}
