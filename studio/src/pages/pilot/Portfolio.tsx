import { policyText } from "../../api/styles";
import { exitEstimate } from "../../api/fees";
import { useEffect, useRef, useState } from "react";
import { money, pct, type Account, type Evidence } from "../../api/pilot";
import { usePickTask } from "../picks/usePickTask";
import "./portfolio.css";

const advice = { hold: "持有", watch: "重点观察", sell: "建议卖出" };
const arms = { A: "纯规则", B: "原版 AI", C: "V7 综合研判" };
const delta = (value: number) => (value > 0 ? "+" : "") + money(value);
const metric = (value?: number | null, unit = "") => (value == null ? "—" : value.toFixed(2) + unit);

function Research({ data: e }: { data: Evidence }) {
  const lines = [
    ["60 日涨幅", metric(e.ret60, "%")],
    ["初筛收盘 PE", metric(e.close_pe)],
    ["行业 20 日", metric(e.industry20, "%")],
    ["个股 20 日", metric(e.ret20, "%")],
    ["日波动率", metric(e.vol20, "%")],
    ["距 20 日均线", metric(e.ma20_gap, "%")],
    ["RSI 14", metric(e.rsi14)],
    ["MACD 柱 / 股价", metric(e.macd_hist_pct, "%")],
    ["较前 20 日均量", metric(e.volume_ratio, " 倍")],
    ["净资产收益率", metric(e.roe, "%")],
    ["净利润同比", metric(e.growth, "%")],
    ["营收同比", metric(e.revenue, "%")],
    ["经营现金流", metric(e.operating_cash == null ? null : e.operating_cash / 1e8, " 亿")],
    ["资产负债率", metric(e.debt_pct, "%")],
    ["市盈率 PE", metric(e.pe)],
    ["市净率 PB", metric(e.pb)],
    ["本地 PE 分位", metric(e.pe_percentile, "%")],
    ["待核实公告", e.notice_flags ?? "—"],
    ["偏消极新闻", e.negative_news ?? "—"],
    ["偏积极新闻", e.positive_news ?? "—"],
  ];
  return (
    <details className="pf-research">
      <summary>查看入选时的指标和来源</summary>
      <dl>
        {lines.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <small>
        估值日期 {e.valuation_day || "—"} · 缺失显示 —，本地 PE 历史至少需 20 次收盘记录。新闻与公告按标题关键词分类。
      </small>
      {e.links?.map((link) => (
        <a href={link.url} key={link.url} target="_blank" rel="noopener noreferrer">
          {link.day}　{link.title} ↗
        </a>
      ))}
    </details>
  );
}

export function Portfolio({
  book,
  select,
  sell,
}: {
  book: Account;
  select: (id: string) => void;
  sell: (symbol: string) => void;
}) {
  const { task, begin, message, waiting, sending } = usePickTask("review");
  const [confirm, setConfirm] = useState("");
  const seen = useRef("");
  const ownTask = task?.account === book.id;
  const last = book.reviews?.at(-1);
  const basket = book.selection;
  const estimate = book.estimate;
  const open = Object.keys(book.positions).length;
  const exits = book.orders.filter((o) => o.side === "sell" && o.realized != null);
  const wins = exits.filter((o) => (o.realized ?? 0) > 0).length;
  const market = basket?.market;
  useEffect(() => {
    if (ownTask && task?.status === "completed" && seen.current !== task.run && last?.run !== task.run) {
      seen.current = task.run;
      select(book.id);
    }
  }, [ownTask, task, book.id, last, select]);
  if (!basket) return null;
  return (
    <div className="pf">
      {basket.policy && (
        <p>
          <b>建仓风格</b>　{policyText(basket.policy)} · 初筛 {basket.policy.eligible} 只
        </p>
      )}
      {estimate && (
        <div className="pf-summary">
          <span>
            持仓浮盈亏 <b>{delta(estimate.floating)} 元</b>
          </span>
          <span>
            已实现盈亏 <b>{delta(estimate.realized)} 元</b>
          </span>
          <small>浮盈亏已扣买入手续费，已实现盈亏已扣买入和卖出手续费。</small>
        </div>
      )}
      {estimate?.index_return != null && (
        <div className="pf-summary">
          <span>
            同期沪深 300　<b>{pct(estimate.index_return)}</b>
          </span>
          <span>
            相对指数　
            <b>{((estimate.equity / book.config.capital - 1 - estimate.index_return) * 100).toFixed(2)} 个百分点</b>
          </span>
          <small>从首次建仓起算，按价格指数比较</small>
        </div>
      )}
      {book.comparison && (
        <section>
          <h3>同批对照 · 扣费后收益</h3>
          <div className="pf-arms">
            {book.comparison.map((c) => (
              <button key={c.id} aria-pressed={c.id === book.id} onClick={() => select(c.id)}>
                <b>
                  {c.arm}　{arms[c.arm]}
                </b>
                <strong>{pct(c.equity / c.capital - 1)}</strong>
                <small>
                  ¥{money(c.equity)}　持有 {c.held} 只 · 卖出 {c.exits} 只
                </small>
                <small>
                  收盘最大回撤 {pct(c.max_dd)} · 费用 ¥{money(c.fees)}
                </small>
                <small>
                  结算至 {c.asof} · {c.note}
                </small>
              </button>
            ))}
          </div>
          <small>
            {book.comparison.length < 3 ? "仅显示仍在列表中的对照账户。" : ""}
            点击切换账户。各组使用相同初始资金和候选池，实际成交数量可能不同。手动卖出或暂停也会影响比较。
          </small>
        </section>
      )}
      <section>
        <div className="pf-header">
          <h3>持仓与退出计划</h3>
          {open > 0 && book.status === "active" && (
            <button
              className="mm-btn mm-btn--primary"
              disabled={waiting}
              onClick={() => void begin({ channel: "review", account: book.id, revision: book.revision })}
            >
              {sending ? "正在提交…" : ownTask && task?.status === "running" ? "正在复核…" : "AI 复核持仓与卖出时机"}
            </button>
          )}
        </div>
        {open > 0 && (
          <small>
            每次复核调用模型一次，可能计费。发送匿名指标、盈亏比例和原退出条件。页面刷新不调用模型，AI 不会自动卖出。
          </small>
        )}
        {market && (
          <p>
            选股时大盘{market.regime} · 20 日上涨占比 {metric(market.breadth20, "%")} · 中位涨幅{" "}
            {metric(market.median20, "%")} · 风控排除 {basket.veto} 只
          </p>
        )}
        {task?.status === "running" && <p role="status">{ownTask ? task.stage : "另一个账户正在复核"}… 可切换页面</p>}
        {(message || (ownTask && task?.error)) && <p role="alert">{message || task?.error}</p>}
        {last && (
          <p>
            最近复核 {last.at.slice(0, 19).replace("T", " ")} · {last.model} · 当时大盘{last.market.regime}
            。建议仅对应复核时的数据。
          </p>
        )}
        {basket.items.map((p) => {
          const code = p.symbol,
            pos = book.positions[code];
          const exit = exits.find((o) => o.symbol === code);
          const entry = book.orders.find((o) => o.side === "buy" && o.symbol === code);
          const view = last?.rows[code];
          const mark = pos && (estimate?.marks[code] ?? pos.mark);
          const preview = pos && exitEstimate(book.config, mark * pos.units, pos.cost * pos.units);
          const locked = !!entry && entry.date >= (estimate?.market_day ?? entry.date);
          const available = estimate?.marks[code] != null && estimate.session && !locked && book.status === "active";
          return (
            <article key={code}>
              <div className="pf-header">
                <b>
                  {p.name}　
                  <small>
                    {code} · {p.industry}
                  </small>
                </b>
                {pos ? (
                  <strong>
                    {delta((mark - pos.cost) * pos.units)} 元　{pct(mark / pos.cost - 1)}
                  </strong>
                ) : (
                  <span>{exit ? "已卖出 · " + delta(exit.realized ?? 0) + " 元" : entry?.reason || "等待建仓"}</span>
                )}
              </div>
              {pos && (
                <small>
                  {book.entered_at ? pos.units + " 股" : pos.units.toFixed(2) + " 复权份额"}　单位成本{" "}
                  {pos.cost.toFixed(3)}　{estimate?.marks[code] == null ? "账面价" : "估值单价"} {mark.toFixed(3)}　市值
                  ¥{money(mark * pos.units)}
                </small>
              )}
              {view && pos && (
                <small>　自复核以来收益率变化 {(100 * (mark / pos.cost - 1) - view.pnl).toFixed(2)} 个百分点</small>
              )}
              {p.signals && (
                <small>
                  初筛分 {p.score?.toFixed(1)}　质量 {p.signals.quality?.toFixed(1) ?? "—"} · 成长{" "}
                  {p.signals.growth?.toFixed(1) ?? "—"} · 价值动量 {p.signals.value_momentum?.toFixed(1) ?? "—"}
                </small>
              )}
              {p.reason && (
                <p>
                  <b>入选依据</b>　{p.reason}
                </p>
              )}
              {p.exit_if && (
                <p>
                  <b>退出条件</b>　{p.exit_if}
                </p>
              )}
              {!!p.evidence?.flags.length && <p className="pf-watch">{p.evidence.flags.join(" · ")}</p>}
              {p.evidence && <Research data={p.evidence} />}
              {view && (
                <div className="pf-advice" data-action={view.action}>
                  <b>{advice[view.action]}</b>　{view.reason}
                  <p>复核条件　{view.trigger}</p>
                  <small>
                    复核时{view.live ? "盘中" : "账面"}收益 {metric(view.pnl, "%")}　{view.flags.join(" · ")}
                  </small>
                </div>
              )}
              {pos && (
                <div className="pf-exit">
                  {available ? (
                    confirm === code ? (
                      <>
                        <span>
                          全部卖出预计手续费 ¥{money(preview.fee)}，扣费后盈亏 {delta(preview.net)} 元。
                          确认时按最新报价和滑点模拟成交，无法撤销。
                        </span>
                        <button className="mm-btn" onClick={() => setConfirm("")}>
                          取消
                        </button>
                        <button
                          className="mm-btn"
                          onClick={() => {
                            setConfirm("");
                            sell(code);
                          }}
                        >
                          确认模拟卖出
                        </button>
                      </>
                    ) : (
                      <button
                        className="mm-btn"
                        disabled={task?.status === "running" && ownTask}
                        onClick={() => setConfirm(code)}
                      >
                        模拟卖出
                      </button>
                    )
                  ) : (
                    <small>{locked ? "按 T+1 模拟，买入当天不能卖出。" : "盘中有有效报价时可模拟卖出。"}</small>
                  )}
                </div>
              )}
            </article>
          );
        })}
        {!!exits.length && (
          <p>
            卖出复盘 · 共卖出 {exits.length} 只，其中 {wins} 只扣费后盈利。未卖出的浮盈亏不计入已实现收益。
          </p>
        )}
        {!!book.reviews?.length && (
          <details>
            <summary>历史复核 · {book.reviews.length} 次</summary>
            {book.reviews
              .slice()
              .reverse()
              .map((r) => (
                <article key={r.run}>
                  <b>{r.at.slice(0, 19).replace("T", " ")}</b>
                  {Object.entries(r.rows).map(([k, v]) => (
                    <p key={k}>
                      {k}　{advice[v.action]} · {v.reason}　{v.trigger}
                    </p>
                  ))}
                </article>
              ))}
          </details>
        )}
      </section>
    </div>
  );
}
