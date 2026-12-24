import { Manual } from "./picks/Manual";
import { usePickTask } from "./picks/usePickTask";
import { Automatic } from "./picks/Automatic";
import { Fragment, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import * as api from "../api/picks";
import type { Screen, Pick } from "../api/picks";
import { Evidence, History } from "./picks/Evidence";
import "./lab.css";
import "./picks/picks.css";

function Trend({ values }: { values: number[] }) {
  if (values.length < 2) return <span>—</span>;
  const min = Math.min(...values),
    span = Math.max(...values) - min || 1;
  const points = values
    .map((v, i) => [(100 * i) / (values.length - 1), 30 - (27 * (v - min)) / span].join(","))
    .join(" ");
  return (
    <svg className="pk-line" viewBox="0 0 100 33" role="img" aria-label="近30日走势">
      <polyline
        fill="none"
        stroke={values[values.length - 1] >= values[0] ? "#be5041" : "#14765a"}
        strokeWidth="1.8"
        strokeLinejoin="round"
        points={points}
      />
    </svg>
  );
}
function Row({
  p,
  s,
  place,
  open,
  toggle,
  follow,
  news,
  busy,
}: {
  p: Pick;
  s: Screen;
  place: number;
  open: boolean;
  toggle: () => void;
  follow: () => void;
  news: () => void;
  busy: boolean;
}) {
  const watching = s.watch.some((w) => w.symbol === p.symbol);
  const quality = s.strategy.factors.includes("quality");
  return (
    <Fragment>
      <div className="pk-row" data-open={open}>
        <button
          className="pk-star"
          disabled={busy}
          aria-label={(watching ? "移出自选 " : "加入自选 ") + p.name}
          aria-pressed={watching}
          onClick={follow}
        >
          {watching ? "★" : "☆"}
        </button>
        <button className="pk-grid" onClick={toggle} disabled={!p.available} aria-expanded={open}>
          <span className="pk-place">{place || "·"}</span>
          <span className="pk-name">
            <strong>{p.name}</strong>
            <small>
              {p.symbol}　{p.report?.industry}
            </small>
          </span>
          <span className="pk-score">
            {p.score?.toFixed(1) ?? "—"}
            <i>
              <i style={{ width: (p.score || 0) + "%" }} />
            </i>
          </span>
          <Trend values={p.line} />
          <span className="pk-reasons">
            {p.available ? (
              <>
                {s.strategy.factors.length === 1 && quality ? (
                  <>净资产收益率 {api.pct(p.report?.roe ?? null, false)}</>
                ) : (
                  <>
                    {s.strategy.window}日涨跌 <b>{api.pct(p.change)}</b>　日波动 {api.pct(p.vol, false)}
                  </>
                )}
                <small className={p.risks.length ? "pk-warn" : ""}>
                  {p.risks[0] || (p.report ? "净利润同比 " + api.pct(p.report.growth) : "缺少财报")}
                  {p.risks.length > 1 ? " 等 " + p.risks.length + " 项" : ""}
                </small>
              </>
            ) : (
              "已不在股票池"
            )}
          </span>
          <span className="pk-chevron">{open ? "−" : "＋"}</span>
        </button>
      </div>
      {open && p.available && <Evidence item={p} screen={s} load={news} busy={busy} />}
    </Fragment>
  );
}

export function PicksPage() {
  const [s, set] = useState<Screen>();
  const [question, edit] = useState(api.presets[0][1]);
  const [ai, enable] = useState(false);
  const [tab, select] = useState(0);
  const [detail, expand] = useState("");
  const [error, fail] = useState("");
  const [busy, status] = useState("读取沪深300快照…");
  const [search, type] = useState("");
  const [notice, info] = useState("");
  const parser = usePickTask("interpret");
  const parsed = parser.task;
  const appliedRun = useRef<string>("");
  const [defaultLoaded, loaded] = useState(false);
  const navigate = useNavigate();
  async function action(label: string, task: () => Promise<void>) {
    status(label);
    fail("");
    info("");
    try {
      await task();
    } catch (e) {
      fail(e instanceof Error ? e.message : "请求失败，请重试。");
    } finally {
      status("");
    }
  }
  function switchTab(index: number) {
    select(index);
    expand("");
    type("");
  }
  function run(text: string, model = false) {
    if (parser.waiting || busy) return;
    edit(text);
    void parser.begin({ channel: "interpret", question: text, ai: model });
  }
  useEffect(() => {
    if (parsed === undefined || parser.sending) return;
    const strategy = parsed?.result?.strategy;
    const nextId = parsed?.run ?? "initial";
    if (appliedRun.current === nextId || (defaultLoaded && !strategy)) return;
    if (defaultLoaded && busy) return;
    appliedRun.current = parsed?.status === "running" ? "waiting" : nextId;
    const text = strategy ? api.strategyText(strategy) : api.presets[0][1];
    if (!defaultLoaded && strategy) edit(text);
    void action("正在计算排名…", async () => {
      const result = await api.run(text);
      set(result);
      switchTab(0);
    }).finally(() => loaded(true));
  }, [parsed, defaultLoaded, parser.sending, busy]);
  const plan = s?.strategy;
  const summary = plan ? plan.factors.map((f) => api.factors[f]).join("、") : "";
  const applied = plan ? api.strategyText(plan) : api.presets[0][1];
  async function reload() {
    const next = await api.run(applied);
    set(next);
    return next;
  }
  const [update, track] = useState<api.Update>();
  const [syncError, warn] = useState("");
  const [pending, sending] = useState(false);
  const last = useRef<string | null>(null);
  const refreshing = !!update?.running || pending;
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const data = await api.updateStatus();
        if (!cancelled) {
          track(data);
          warn("");
        }
      } catch (e) {
        if (!cancelled) warn(String(e));
      }
      if (!cancelled) timer = setTimeout(read, update?.running ? 2200 : 30000);
    }
    void read();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [update?.running, pending]);
  useEffect(() => {
    if (!update || busy || pending || update.running) return;
    const id = update.finished || "";
    const changed = last.current !== null && last.current !== id;
    last.current = id;
    if (!changed && (!s || update.snapshot === s.snapshot)) return;
    if (!update.snapshot) return;
    void action("更新筛选结果…", async () => {
      try {
        await reload();
      } catch (e) {
        if (!plan?.factors.includes("quality")) throw e;
        const fresh = await api.run(api.presets[0][1]);
        set(fresh);
        edit(api.presets[0][1]);
        info("新快照缺少对应财报，已切换至强势低波。");
      }
    });
  }, [update, busy, pending]);
  async function sync(auto?: boolean) {
    sending(true);
    warn("");
    try {
      track(auto === undefined ? await api.refresh() : await api.updateStatus(auto));
    } catch (e) {
      warn(String(e));
    } finally {
      sending(false);
    }
  }
  function follow(code: string, on: boolean) {
    void action("保存自选…", async () => {
      await api.follow(code, on);
      await reload();
      type("");
      if (!on && detail === code) expand("");
    });
  }
  const risks = api.riskCount(s?.watch || []);
  const items = tab === 1 ? s?.watch : s?.picks;
  return (
    <main className="mm lab pk min-h-0 flex-1 overflow-auto">
      <div className="mx-auto max-w-5xl">
        <header className="pk-flex">
          <div>
            <h1>智能选股</h1>
            <small>沪深 300　/　仅供研究，不连接券商</small>
          </div>
          <div className="pk-tools">
            <button disabled={!!busy || refreshing} onClick={() => sync()}>
              {refreshing ? "正在更新…" : "↻ 更新全部"}
            </button>
          </div>
        </header>
        <div className="pk-update">
          <label>
            <input
              type="checkbox"
              checked={!!update?.auto}
              disabled={!update || pending}
              onChange={(e) => sync(e.target.checked)}
            />
            每天 16:00 更新行情和财报
          </label>
          <span>
            {refreshing
              ? update?.progress || "准备更新…"
              : update?.finished
                ? "上次检查 " + update.finished.slice(0, 16).replace("T", " ")
                : "服务运行时生效，启动时补查"}
          </span>
          {s && (
            <span>
              财报 {s.period} · {s.coverage} 家
            </span>
          )}
          {syncError && (
            <span className="pk-error" role="alert">
              {syncError}
            </span>
          )}
          {!refreshing &&
            update?.errors?.map((msg) => (
              <span className="pk-error" key={msg}>
                {msg}
              </span>
            ))}
        </div>
        {s && (
          <Automatic
            disabled={!!busy || refreshing}
            snapshot={s.snapshot}
            date={s.end}
            opened={(id) => navigate("/pilot?account=" + id)}
          />
        )}
        <section className="pk-search">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              run(question, ai);
            }}
          >
            <input
              aria-label="选股条件"
              placeholder="例如，近20日强势、低波动的10只股票"
              maxLength={250}
              value={question}
              onChange={(e) => edit(e.target.value)}
            />
            <button className="mm-btn mm-btn--primary" disabled={!!busy || parser.waiting || !question.trim()}>
              开始筛选
            </button>
          </form>
          <div className="pk-flex">
            <div className="pk-tools">
              {api.presets.map(([title, text]) => (
                <button
                  key={title}
                  disabled={!!busy || parser.waiting}
                  aria-pressed={text === question}
                  onClick={() => run(text)}
                >
                  {title}
                </button>
              ))}
            </div>
            <label>
              <input type="checkbox" checked={ai} onChange={(e) => enable(e.target.checked)} /> AI 解析
              {ai ? " · 提交时发送条件，可能计费" : "（可选）"}
            </label>
          </div>
        </section>
        {parser.message && (
          <p role="alert" className="lab-verdict" data-warning="true">
            {parser.message}
          </p>
        )}
        {parser.sending || parsed?.status === "running" ? (
          <p role="status" className="lab-verdict">
            {parser.sending ? "提交筛选任务" : parsed?.stage}… 可切换页面，返回后查看结果。
          </p>
        ) : (
          parsed?.error && (
            <p className="lab-verdict" role="alert" data-warning="true">
              {parsed.error} 以下仍显示之前的筛选结果。
            </p>
          )
        )}
        {error && (
          <div className="lab-verdict" role="alert" data-warning="true">
            {error}
            {s && " 当前仍显示上次成功的结果。"}
          </div>
        )}
        {(busy || notice) && (
          <p role="status" className="lab-verdict">
            {busy || notice}
          </p>
        )}
        {s && (
          <>
            <section className="pk-market">
              <div>
                <small>收盘快照 · 非实时</small>
                <strong>{s.end}</strong>
              </div>
              <div>
                <small>近 {s.strategy.window} 日上涨</small>
                <strong>
                  {s.market.up} <small>/ {s.market.valid} 只</small>
                </strong>
              </div>
              <div>
                <small>涨跌幅中位数</small>
                <strong>{api.pct(s.market.median)}</strong>
              </div>
              <div>
                <small>行业涨幅中位数领先 · 至少 3 家</small>
                <strong>
                  {s.market.sectors.slice(0, 2).map((a) => (
                    <span key={a.name}>
                      {a.name} {api.pct(a.change)}{" "}
                    </span>
                  ))}
                  {!s.market.sectors.length && "请更新全部"}
                </strong>
              </div>
            </section>
            {(s.age > 1 || !s.coverage) && (
              <p className="pk-note">
                {s.age > 1 && "行情距今 " + s.age + " 个自然日。可更新全部，休市时保留最近交易日。"}
                {!s.coverage && "点击更新全部，补齐公司名、行业与财务数据。"}
              </p>
            )}
            <Manual
              key={s.snapshot}
              screen={s}
              disabled={!!busy || refreshing}
              opened={(id) => navigate("/pilot?account=" + id)}
            />
            <section className="pk-panel">
              <nav>
                {["候选股票 " + s.picks.length, "我的自选 " + s.watch.length, "历史表现"].map((name, i) => (
                  <button key={i} aria-pressed={tab === i} onClick={() => switchTab(i)}>
                    {name}
                    {i === 1 && risks > 0 && <em>{risks} 只提醒</em>}
                  </button>
                ))}
              </nav>
              {tab === 1 ? (
                <div className="pk-add">
                  <input
                    placeholder="输入公司名或代码添加自选"
                    aria-label="查找股票"
                    value={search}
                    onChange={(e) => type(e.target.value)}
                  />
                  {search.trim() && (
                    <div>
                      {api
                        .match(s.directory, search)
                        .slice(0, 6)
                        .map((m) => (
                          <button
                            key={m.symbol}
                            disabled={!!busy || s.watch.some((p) => p.symbol === m.symbol)}
                            onClick={() => follow(m.symbol, true)}
                          >
                            ＋ {m.name} {m.symbol}
                          </button>
                        ))}
                      {!api.match(s.directory, search).length && "未找到匹配的沪深300成分股。"}
                    </div>
                  )}
                  <small>按当前条件显示分数。每次重新筛选或载入行情时检查风险，公告需在详情中单独获取。</small>
                </div>
              ) : (
                <details className="pk-method">
                  <summary>
                    {s.strategy.window} 日 · {summary}　/　{s.eligible} 只可选　·　评分说明
                  </summary>
                  <p>
                    每天用当时的成分股排名。强势看涨幅，反转优先跌幅大的股票，低波动优先日涨跌幅标准差小的股票。基本面要求归母净利润、净资产收益率和净利润同比均为正，按后两项的平均百分位打分。所选条件等权平均，满分
                    100，分数不代表上涨概率。风险与公告只作提示。
                  </p>
                  <p>
                    财报截至 {s.period}，覆盖 {s.coverage}/{s.directory.length} 家。
                    {s.fetched && "获取时间 " + s.fetched.slice(0, 10)}。行情来自 Qlib 与腾讯日线，成分截至{" "}
                    {s.membership}，最新收盘覆盖 {s.quoteCount} 只。财报与公告来自东方财富。
                  </p>
                </details>
              )}
              {tab === 2 ? (
                <History
                  screen={s}
                  busy={!!busy}
                  start={() =>
                    action("提交价格研究…", async () => {
                      if (s.question) {
                        const job = await api.research(s.question, s.snapshot);
                        navigate("/loop?job=" + job.id);
                      }
                    })
                  }
                />
              ) : (
                <>
                  {!!items?.length && (
                    <div className="pk-head">
                      <div className="pk-grid">
                        <span className="pk-place">#</span>
                        <span>股票 / 行业</span>
                        <span>匹配分</span>
                        <span className="pk-line">30 日走势</span>
                        <span className="pk-reasons">筛选依据与风险</span>
                      </div>
                    </div>
                  )}
                  {items?.map((p, i) => (
                    <Row
                      key={p.symbol}
                      p={p}
                      s={s}
                      place={tab === 0 ? i + 1 : 0}
                      open={detail === p.symbol}
                      toggle={() => expand(detail === p.symbol ? "" : p.symbol)}
                      busy={!!busy}
                      follow={() => follow(p.symbol, !s.watch.some((w) => w.symbol === p.symbol))}
                      news={() =>
                        action("获取公告…", async () => {
                          await api.news(p.symbol, s.snapshot);
                          await reload();
                        })
                      }
                    />
                  ))}
                  {!items?.length && (
                    <p className="pk-section">
                      {tab === 1
                        ? "点击候选股旁的 ☆ 或在上方搜索，加入自选后可持续查看风险。"
                        : "没有满足全部条件的股票。请调整筛选条件或更新数据。"}
                    </p>
                  )}
                </>
              )}
            </section>
            <footer>点击股票查看走势、财报、风险与公告。筛选结果仅供研究，历史表现不代表未来收益。</footer>
          </>
        )}
      </div>
    </main>
  );
}
