import { Link, useSearchParams } from "react-router-dom";
import { AgentFlow } from "./pilot/AgentFlow";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import * as loop from "../api/loop";
import type { Command, Index, Job, Objective, Status, Trial } from "../api/loop";
import type { TeamMode } from "../api/team";
import { CurveOverlay } from "../components/widgets";
import { lang, t } from "../i18n";
import { saveText } from "../api/download";
import "./lab.css";
import "./team.css";
import "./loop.css";

const states: Record<Status, string> = {
  queued: t("排队中"),
  running: t("运行中"),
  pausing: t("正在暂停"),
  paused: t("已暂停"),
  approval: t("待审批"),
  cancelled: t("已取消"),
  completed: t("已完成"),
  failed: t("失败"),
};
const stages: Record<string, string> = {
  hypothesis: t("新假设"),
  audit: t("代码检查"),
  plan: t("研究规划"),
  trial: t("审查与回测"),
  reflect: t("优化建议"),
  validate: t("留出验证"),
  pause: t("暂停"),
  continue: t("继续执行"),
  cancel: t("取消任务"),
  done: t("已完成"),
  planner: t("规划"),
  coder: t("代码生成"),
  reviewer: t("独立审查"),
  optimizer: t("参数优化"),
};
const pct = (v: number) => (v * 100).toFixed(2) + "%";
const value = (v: number | null) => (v == null ? "—" : v.toFixed(4));
const objectiveName = (metric: Objective) => (metric === "ratio" ? t("收益回撤比") : "Rank IC");
const defaultQuestion =
  lang === "en" ? "Optimize 20-day low volatility over the next 5 days" : "优化20日低波动策略，持有5日";

function Editor({
  index,
  pending,
  start,
  refresh,
}: {
  index: Index;
  pending: boolean;
  start: (study: loop.Study) => void;
  refresh: () => void;
}) {
  const [question, setQuestion] = useState(defaultQuestion);
  const [mode, setMode] = useState<TeamMode>("rules");
  const [pool, setPool] = useState("");
  const [rounds, setRounds] = useState(5);
  const [objective, setObjective] = useState<Objective>("ratio");
  const [explore, setExplore] = useState(false);
  const [hybrid, setHybrid] = useState(false);
  const [rag, setRag] = useState(false);
  const [single, setSingle] = useState(false);
  const [approval, setApproval] = useState(false);
  const [target, setTarget] = useState("");
  const [docker, setDocker] = useState(false);
  const snap = index.snapshots.find((s) => s.universe === pool) ?? index.snapshots[0];
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!snap || !question.trim() || pending || (mode === "model" && !index.model)) return;
    start({
      question,
      mode,
      universe: snap.universe,
      snapshot: snap.id,
      rounds,
      approval,
      objective,
      explore,
      rag,
      hybrid: Boolean(mode === "model" && index.embed && rag && hybrid),
      strategy: mode === "model" && single ? "single" : "team",
      target: target ? Number(target) : null,
      engine: docker && index.docker ? "docker" : "rules",
    });
  }
  return (
    <form onSubmit={submit} className="lab-card space-y-3">
      <div className="team-meta">
        <h2>{t("新建实验")}</h2>
        <div className="team-mode">
          {(["rules", "model"] as const).map((m) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}>
              {m === "rules" ? t("离线规则") : t("多智能体 API")}
            </button>
          ))}
        </div>
      </div>
      <input
        className="loop-question"
        required
        maxLength={450}
        value={question}
        aria-label={t("研究问题")}
        onChange={(e) => setQuestion(e.target.value)}
      />
      <div className="lab-controls loop-fields">
        <label>
          {t("股票池")}
          <select value={snap?.universe ?? ""} onChange={(e) => setPool(e.target.value)}>
            {index.snapshots.map((s) => (
              <option key={s.universe} value={s.universe}>
                {s.universe === "csi300" ? t("沪深 300 · 历史成分") : t("固定 16 股 · 对照")}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("优化目标")}
          <select
            value={objective}
            onChange={(e) => {
              setObjective(e.target.value as Objective);
              setTarget("");
            }}
          >
            <option value="ratio">{t("收益回撤比")}</option>
            <option value="rank_ic">Rank IC</option>
          </select>
        </label>
        <label>
          {t("最多轮数")}
          <select value={rounds} onChange={(e) => setRounds(Number(e.target.value))}>
            {Array.from({ length: 8 }, (_, i) => (
              <option key={i}>{i + 1}</option>
            ))}
          </select>
        </label>
        <label>
          {t("达标即停")}
          <input
            type="number"
            step="any"
            min={0.000001}
            max={objective === "ratio" ? 100 : 1}
            value={target}
            placeholder={t("可选")}
            onChange={(e) => setTarget(e.target.value)}
          />
        </label>
        <button
          className="mm-btn mm-btn--primary"
          disabled={!snap || pending || !question.trim() || (mode === "model" && !index.model)}
        >
          {t("启动实验")}　→
        </button>
      </div>
      <div className="team-meta">
        <div className="loop-options">
          <label>
            <input type="checkbox" checked={approval} onChange={(e) => setApproval(e.target.checked)} /> {t("逐轮审批")}
          </label>
          <label>
            <input type="checkbox" checked={explore} onChange={(e) => setExplore(e.target.checked)} /> {t("探索新假设")}
          </label>
          <label>
            <input type="checkbox" checked={rag} onChange={(e) => setRag(e.target.checked)} /> {t("检索知识库")}
          </label>
          {mode === "model" && (
            <label>
              <input type="checkbox" checked={single} onChange={(e) => setSingle(e.target.checked)} /> {t("仅模型规划")}
            </label>
          )}
          {mode === "model" && rag && index.embed && (
            <label>
              <input type="checkbox" checked={hybrid} onChange={(e) => setHybrid(e.target.checked)} />
              {t("允许向向量与已配置的重排服务发送问题和最多 24 条片段")}
            </label>
          )}
          {index.docker && (
            <label>
              <input type="checkbox" checked={docker} onChange={(e) => setDocker(e.target.checked)} />{" "}
              {t("Docker 复核")}
            </label>
          )}
          <details>
            <summary>{t("实验口径")}</summary>
            <p>
              {t(
                "可用动量、反转、低波动、均线偏离、高点回撤。省略两个周期时默认回看 20 日、持有 5 日。最多三个因子等权合并排名，默认只调整首个因子。",
              )}
            </p>
            <p>{t("探索模式还可使用上涨占比和收益偏度，自动新增、移除或替换因子。检索结果可影响候选顺序。")}</p>
            <p>
              {t(
                "前 75% 行情含 120 日预热期，后 25% 只验证入选版本。按信号选前 20%，次日收盘等权买入，持有到期全部卖出，单边费用 0.1%。收益回撤比为区间净收益除以最大回撤。",
              )}
            </p>
            <p>{t("未成交份额留现金，持仓缺价按前值估算。未模拟涨跌停和流动性限制。离线规则使用白名单计算。")}</p>
          </details>
        </div>
        <small>{snap ? snap.start + "  →  " + snap.end : t("当前股票池还没有快照。")}</small>
      </div>
      {mode === "model" && (
        <div className="team-meta">
          <small>
            {index.model
              ? index.model + " · " + t("最多 {0} 次请求，发送问题、方案、代码和研究期汇总指标。", [5 * rounds])
              : t("模型 API 留空。请在左侧「模型设置」填写后刷新配置。")}
          </small>
          {rag && <small className="loop-warn">{t("选中检索时，最多四条相关片段会随问题发送给模型。")}</small>}
          <button className="mm-btn" type="button" onClick={refresh}>
            {t("刷新配置")}
          </button>
        </div>
      )}
    </form>
  );
}

function Controls({
  job,
  pending,
  act,
}: {
  job: Job;
  pending: boolean;
  act: (action: Command, window?: number) => void;
}) {
  const [edit, setEdit] = useState("");
  const canContinue = ["approval", "paused", "failed"].includes(job.status);
  const preview = canContinue && job.proposal;
  if (["completed", "cancelled"].includes(job.status)) return null;
  return (
    <div className="loop-actions">
      {preview && job.seed && (
        <strong>
          {(preview.plan ?? job.seed).ideas
            .map((idea, i) => (i ? idea.lookback : edit || preview.lookback) + "d " + idea.factor)
            .join(" + ")}{" "}
          · {t("持有 {0} 日", [job.seed.horizon])}
        </strong>
      )}
      {preview && (
        <label>
          {preview.note}　{t("回看天数")}
          <input
            type="number"
            value={edit}
            placeholder={String(preview.lookback)}
            min={2}
            max={120}
            onChange={(e) => setEdit(e.target.value)}
          />
        </label>
      )}
      {canContinue && (
        <button
          className="mm-btn mm-btn--primary"
          disabled={pending}
          onClick={() => act("continue", preview && edit ? Number(edit) : undefined)}
        >
          {job.phase === "validate" ? t("批准留出验证") : job.status === "approval" ? t("批准本轮") : t("继续执行")}
        </button>
      )}
      {["running", "queued"].includes(job.status) && (
        <button className="mm-btn" disabled={pending} onClick={() => act("pause")}>
          {t("暂停")}
        </button>
      )}
      <button className="mm-btn" disabled={pending} onClick={() => act("cancel")}>
        {t("取消任务")}
      </button>
    </div>
  );
}

function Comparison({ job }: { job: Job }) {
  const winner = job.rows[(job.best ?? 1) - 1];
  const test = job.test;
  const metric = job.query.objective;
  const series = job.rows.map((r) => ({
    name: "V" + r.number + " · " + r.label,
    points: r.metrics.curve,
    bold: winner === r,
  }));
  return (
    <>
      <div className="loop-metrics">
        <div>
          <small>{t("研究期领先版本")}</small>
          <strong>
            V{job.best} · {winner.label}
          </strong>
        </div>
        <div>
          <small>
            {t("研究期")} · {objectiveName(metric)}
          </small>
          <strong>{value(winner.metrics[metric])}</strong>
        </div>
        <div>
          <small>
            {t("留出验证")} · {objectiveName(metric)}
          </small>
          <strong>{test ? value(test[metric]) : t("未开启")}</strong>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="team-table loop-table">
          <thead>
            <tr>
              <th>{t("研究期版本")}</th>
              <th>{t("净收益")}</th>
              <th>{t("最大回撤")}</th>
              <th>{t("收益回撤比")}</th>
              <th>Rank IC</th>
              <th>{t("计算来源")}</th>
            </tr>
          </thead>
          <tbody>
            {job.rows.map((r) => (
              <tr key={r.number} data-selected={winner === r}>
                <td>
                  V{r.number}　{r.label}
                </td>
                <td>{pct(r.metrics.net)}</td>
                <td>{pct(r.metrics.drawdown)}</td>
                <td>{value(r.metrics.ratio)}</td>
                <td>{value(r.metrics.rank_ic)}</td>
                <td>{r.reused ? t("复用") : t("本次计算")}</td>
              </tr>
            ))}
          </tbody>
          {test && (
            <tfoot>
              <tr>
                <td>
                  {t("留出验证")} · V{job.best}
                </td>
                <td>{pct(test.net)}</td>
                <td>{pct(test.drawdown)}</td>
                <td>{value(test.ratio)}</td>
                <td>{value(test.rank_ic)}</td>
                <td>{t("本次计算")}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      <small>
        {t("研究期")}　{winner.metrics.start} → {winner.metrics.end}　·　{t("持有 {0} 日", [winner.plan.horizon])}
        {test && (
          <>
            　 /　{t("留出验证")}　{test.start} → {test.end}
          </>
        )}
      </small>
      <CurveOverlay series={series} height={235} label={t("研究期净值")} />
      {test && (
        <details>
          <summary>{t("留出期净值与缺价记录")}</summary>
          <p>{t("买入 {0} 笔，缺价 {1} 次。", [test.trades, test.missing])}</p>
          <CurveOverlay series={[{ name: t("留出验证"), points: test.curve }]} height={210} />
        </details>
      )}
    </>
  );
}

function Source({ rows }: { rows: Trial[] }) {
  const [i, select] = useState(0);
  const row = rows[i] ?? rows[0];
  return (
    <>
      <div className="team-meta">
        <select
          className="team-select"
          value={row.number - 1}
          aria-label={t("研究期版本")}
          onChange={(e) => select(Number(e.target.value))}
        >
          {rows.map((r) => (
            <option key={r.number} value={r.number - 1}>
              V{r.number} · {r.label}
            </option>
          ))}
        </select>
        <button className="mm-btn" onClick={() => saveText(row.source, "signal-v" + row.number + ".py")}>
          {t("下载 Python")}
        </button>
      </div>
      <p>
        {row.note}　{row.review}
      </p>
      {row.reused && (
        <small>
          {t("复用任务")}　{row.reused}
        </small>
      )}
      <pre className="team-code">
        <code>{row.source}</code>
      </pre>
    </>
  );
}

function Results({
  job,
  pending,
  act,
}: {
  job: Job;
  pending: boolean;
  act: (action: Command, window?: number) => void;
}) {
  const [view, setView] = useState(0);
  return (
    <section className="lab-card space-y-3">
      <div className="team-meta">
        <small>
          {job.model || t("离线规则")}　/　
          {job.query.universe === "csi300" ? t("沪深 300 · 历史成分") : t("固定 16 股 · 对照")}
          　/　{new Date(job.created).toLocaleString()}　/　{job.id.slice(0, 8)}
        </small>
        {job.status === "completed" && (
          <Link className="mm-btn" to={"/pilot?job=" + job.id}>
            {t("转入模拟")} →
          </Link>
        )}
        <button className="mm-btn" onClick={() => saveText(JSON.stringify(job, null, 2), job.id + ".json")}>
          {t("导出报告")}
        </button>
      </div>
      <div className="team-meta">
        <h2 className="break-all">{job.query.question}</h2>
        <span role="status" className="loop-badge" data-status={job.status}>
          {states[job.status]} · {job.rows.length} / {job.query.rounds}
        </span>
      </div>
      <div className="loop-track">
        {Array.from({ length: job.query.rounds }, (_, i) => (
          <span key={i} data-filled={i < job.rows.length} />
        ))}
      </div>
      {job.error && (
        <p role="alert" className="text-danger">
          {job.error}
        </p>
      )}
      {job.note && <p>{job.note}</p>}
      {job.previous > 0 && (
        <small className="loop-warn">
          {t("该快照已有 {0} 次留出验证。反复查看后，请换新数据确认结论。", [job.previous])}
        </small>
      )}
      <AgentFlow job={job} />
      <Controls key={job.revision} job={job} pending={pending} act={act} />
      <div className="loop-tabs">
        {[t("版本对比"), t("因子代码"), t("执行记录")].map((tab, i) => (
          <button key={i} aria-pressed={i === view} disabled={!job.rows.length && i === 1} onClick={() => setView(i)}>
            {tab}
          </button>
        ))}
      </div>
      {view === 0 &&
        (job.rows.length ? (
          <Comparison job={job} />
        ) : (
          <small>
            {stages[job.phase]} · {t("首轮完成后展示指标。")}
          </small>
        ))}
      {view === 1 && job.rows.length > 0 && <Source rows={job.rows} />}
      {view === 2 && (
        <>
          <p>
            {t("模型请求 {0} 次", [job.calls])}　·　{job.tokens} tokens{" "}
            {job.unknown > 0 && t("另有 {0} 次用量未知", [job.unknown])}
          </p>
          <ol className="team-log">
            {job.trace.map((event, i) => (
              <li key={i}>
                <span>{event.ms} ms</span>
                {new Date(event.at).toLocaleTimeString()}　{stages[event.role]}　{event.engine === "model" ? "API" : ""}
                {event.tokens != null && " · " + event.tokens + " tokens"}{" "}
                {event.lookback && " → " + event.lookback + "d"} {!event.ok && (event.error || t("失败"))}
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

export function LoopPage() {
  const [params] = useSearchParams();
  const requested = params.get("job");
  const [index, setIndex] = useState<Index>();
  const [job, setJob] = useState<Job>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [offline, setOffline] = useState(false);
  const epoch = useRef(0);
  const refresh = useCallback(
    async (openLatest = false) => {
      const id = ++epoch.current;
      try {
        const data = await loop.overview();
        if (epoch.current !== id) return;
        setIndex(data);
        if (openLatest && (requested || data.history[0])) {
          const loaded = await loop.read(
            requested && /^[a-f0-9]{32}$/.test(requested) ? requested : data.history[0].id,
          );
          if (epoch.current === id) setJob(loaded);
        }
      } catch (e) {
        if (epoch.current === id) setError(String(e));
      }
    },
    [requested],
  );
  useEffect(() => {
    void refresh(true);
    return () => {
      epoch.current++;
    };
  }, [refresh]);
  const liveId = job && loop.active(job.status) ? job.id : undefined;
  useEffect(() => {
    setOffline(false);
    if (!liveId) return;
    return loop.subscribe(
      liveId,
      (incoming) => {
        setJob((current) => loop.mergeJob(current, incoming));
        if (!loop.active(incoming.status)) void refresh();
      },
      setOffline,
    );
  }, [liveId, refresh]);

  async function perform(action: () => Promise<Job>) {
    setPending(true);
    setError("");
    epoch.current++;
    try {
      const result = await action();
      setJob((current) => (current?.id === result.id ? loop.mergeJob(current, result) : result));
    } catch (e) {
      setError(String(e));
      if (job) {
        const latest = await loop.read(job.id).catch(() => undefined);
        if (latest) setJob((current) => loop.mergeJob(current, latest));
      }
    } finally {
      setPending(false);
      void refresh();
    }
  }

  return (
    <main className="mm lab loop-page min-h-0 flex-1 overflow-auto">
      <div className="mx-auto max-w-5xl space-y-4">
        <header className="team-meta">
          <h1>{t("自主研究")}</h1>
          <small>AlphaLab 05　/　LangGraph</small>
        </header>
        {index && (
          <Editor
            index={index}
            pending={pending}
            start={(study) => perform(() => loop.submit(study))}
            refresh={() => refresh()}
          />
        )}
        {error && (
          <p className="text-danger" role="alert">
            {error}{" "}
            <button
              className="mm-btn"
              onClick={() => {
                setError("");
                void refresh(true);
              }}
            >
              {t("刷新")}
            </button>
          </p>
        )}
        {offline && <p role="status">{t("进度连接中断，正在重连。")}</p>}
        {job && (
          <Results
            key={job.id}
            job={job}
            pending={pending}
            act={(action, lookback) => perform(() => loop.control(job, action, lookback))}
          />
        )}
        {index && (
          <section className="lab-card">
            <div className="team-meta">
              <h2>{t("实验历史")}</h2>
              <button className="mm-btn" onClick={() => refresh()}>
                {t("刷新")}
              </button>
            </div>
            {!index.history.length && <small>{t("还没有实验。可直接用上方示例启动第一轮。")}</small>}
            {index.history.map((entry) => (
              <button
                className="lab-history"
                key={entry.id}
                disabled={pending}
                onClick={() => perform(() => loop.read(entry.id))}
              >
                <span className="break-all text-left">{entry.question}</span>
                <small>
                  {states[entry.status]} · {entry.done}/{entry.rounds}　{new Date(entry.updated).toLocaleString()}
                </small>
              </button>
            ))}
          </section>
        )}
      </div>
    </main>
  );
}
