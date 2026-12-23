import { useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { t } from "../../i18n";
import * as pilot from "../../api/pilot";
import type { Account, Action, Finished, Summary } from "../../api/pilot";
import { money, pct } from "../../api/pilot";
import { CurveOverlay } from "../../components/widgets";
import { saveText } from "../../api/download";

const states = { active: t("模拟中"), paused: t("已暂停"), archived: t("已归档") };
const fields = [
  ["capital", t("初始资金（元）"), 10000, 100000000, 1000000],
  ["size", t("持仓上限"), 1, 30, 10],
  ["stop_pct", t("暂停回撤（%）"), 1, 60, 15],
  ["fee_bps", t("单边费用（bp）"), 0, 100, 10],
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
  if (!jobs.length)
    return (
      <Link className="mm-btn" to="/loop">
        {t("先完成一项自主研究")} →
      </Link>
    );
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const num = (key: string) => Number(values.get(key));
    submit({
      job: String(values.get("job")),
      start,
      capital: num("capital"),
      size: num("size"),
      stop_pct: num("stop_pct"),
      fee_bps: num("fee_bps"),
      slip_bps: num("slip_bps"),
      limit_pct: num("limit_pct"),
      auto: values.has("auto"),
    });
  }
  return (
    <form className="space-y-3" onSubmit={onSubmit}>
      <div className="pv-grid">
        <label className="pv-wide">
          {t("选用已验证版本")}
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
            <option value="replay">{t("留出期回放")}</option>
            <option value="forward">{t("最新交易日")}</option>
          </select>
        </label>
        {fields.map(([key, label, min, max, value]) => (
          <label key={key}>
            {label}
            <input name={key} required type="number" min={min} max={max} defaultValue={value} />
          </label>
        ))}
      </div>
      <div className="team-meta">
        <label>
          <input name="auto" type="checkbox" /> {t("追平后自动跟踪新快照")}
        </label>
        <button className="mm-btn mm-btn--primary">{t("创建模拟账户")} →</button>
      </div>
      <small>
        {t(
          "按上个交易日信号选股，下一收盘价模拟成交，保留仍入选的持仓。以复权价格和 100 股一手近似，涨跌限制为统一假设。",
        )}
      </small>
    </form>
  );
}

function Ledger({ book }: { book: Account }) {
  const [orders, setOrders] = useState(false);
  const [page, setPage] = useState(0);
  const positions = Object.entries(book.positions);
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
          {t("累计费用")} ¥{money(book.fees)}　 {t("未成交")} {book.blocked}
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
                  {[t("日期"), t("代码"), t("方向"), t("数量"), t("成交价"), t("费用"), t("结果")].map((x) => (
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
                    <td>{o.units}</td>
                    <td>{o.price?.toFixed(3) ?? "—"}</td>
                    <td>{money(o.fee)}</td>
                    <td>{o.reason || t("已成交")}</td>
                  </tr>
                ))}
              </tbody>
            </>
          ) : (
            <>
              <thead>
                <tr>
                  {[t("代码"), t("数量"), t("单位成本"), t("收盘价"), t("持仓市值"), t("浮动收益")].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {positions.map(([symbol, p]) => (
                  <tr key={symbol}>
                    <td>{symbol}</td>
                    <td>{p.units}</td>
                    <td>{p.cost.toFixed(3)}</td>
                    <td>
                      {p.mark.toFixed(3)} {p.stale && t("沿用前值")}
                    </td>
                    <td>{money(p.units * p.mark)}</td>
                    <td>{pct(p.mark / p.cost - 1)}</td>
                  </tr>
                ))}
              </tbody>
            </>
          )}
        </table>
      </div>
      {!(orders ? rows.length : positions.length) && <small>{t("暂无记录。推进一个交易日后查看。")}</small>}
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

export function BookView({
  book,
  list,
  select,
  act,
}: {
  book: Account;
  list: Summary[];
  select: (uid: string) => void;
  act: (action: Action, sessions?: number) => void;
}) {
  const point = book.curve[book.curve.length - 1];
  const start = book.config.capital;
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
          <select
            aria-label={t("模拟账户")}
            className="team-select"
            value={book.id}
            onChange={(e) => select(e.target.value)}
          >
            {list.map((a) => (
              <option key={a.id} value={a.id}>
                {a.universe.toUpperCase()} · {a.label} · {a.id.slice(0, 6)}
              </option>
            ))}
          </select>
          <span className="loop-badge" data-status={book.status}>
            {states[book.status]} · {book.asof}
          </span>
        </div>
        <div className="pv-stats">
          {[
            [t("总资产"), "¥" + money(point.equity)],
            [t("累计收益"), pct(point.equity / start - 1)],
            [t("当前回撤"), pct(point.drawdown)],
            [t("可用现金"), "¥" + money(book.cash)],
          ].map(([k, v]) => (
            <div key={k}>
              <small>{k}</small>
              <strong>{v}</strong>
            </div>
          ))}
        </div>
        {book.alerts.length > 0 && (
          <p className="lab-verdict" data-warning="true">
            {book.alerts.at(-1)?.date}　{book.alerts.at(-1)?.message}
          </p>
        )}
        {book.curve.length > 1 ? (
          <CurveOverlay series={series} height={245} label={t("账户净值")} />
        ) : (
          <p className="lab-verdict">
            {book.remaining ? t("已建立现金账户。请选择推进天数。") : t("已到最新交易日，等待新快照。")}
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
      <Ledger book={book} />
    </>
  );
}
