import { saveText as save } from "../api/download";
import { useEffect, useState } from "react";
import { CurveOverlay } from "../components/widgets";
import { lang, t } from "../i18n";
import * as team from "../api/team";
import type { Role, TeamMode, TeamOverview, TeamReport } from "../api/team";
import type { Universe } from "../api/lab";
import "./lab.css";
import "./team.css";

const names: Record<Role, string> = {
  planner: t("研究规划"), coder: t("代码生成"), reviewer: t("独立审查"),
  experiment: t("分段实验"), analyst: t("报告汇总"),
};
const examples = lang === "en" ? [
  "Compare 20-day momentum with 10-day reversal over the next 5 days",
  "Test 30-day low volatility over the next 10 days",
  "Compare 20-day mean gap and 60-day drawdown over the next 5 days",
] : [
  "比较20日动量与10日反转，对未来5日收益的预测能力如何？",
  "过去30日低波动与未来10日收益有关系吗？",
  "比较20日均线偏离与60日高点回撤，持有5天",
];
const num = (v: number | null) => v == null ? "—" : v.toFixed(4);
const universeName = (u: Universe) => u === "csi300" ? t("沪深 300 · 历史成分") : t("固定 16 股 · 对照");

function TeamResult({ report }: { report: TeamReport }) {
  const [tab, setTab] = useState<"result" | "code" | "trace">(report.source ? "result" : "trace");
  const [verification, setVerification] = useState("");
  const [checking, setChecking] = useState(false);
  const rows = report.results ?? [];
  const source = report.source;
  const prefix = "alphalab-" + report.id.slice(0, 8);

  async function verify() {
    setChecking(true);
    try {
      const result = await team.verify(report.id);
      setVerification(result.match ? t("代码、检查项和逐日结果一致") : t("复核结果不一致"));
    } catch (reason) {
      setVerification(String(reason));
    } finally {
      setChecking(false);
    }
  }

  return (
    <article className="lab-card space-y-3">
      <div className="team-meta">
        <small>{report.mode === "model" ? report.model : t("离线规则")} · {universeName(report.snapshot.universe)}
          {" · "}{new Date(report.created).toLocaleString()}</small>
        <button className="mm-btn" onClick={() => save(JSON.stringify(report, null, 2), prefix + ".json")}>
          {t("导出报告")}
        </button>
      </div>
      <h2 className="break-words">{report.question}</h2>
      <div className="team-steps">
        {report.trace.map((step, i) => (
          <button key={i} onClick={() => setTab("trace")} data-warning={["revise","blocked","clarify"].includes(step.decision)}>
            <b>{String(i + 1).padStart(2, "0")}</b> {names[step.role]}
            <small>{step.engine === "model" ? "API" : t("本机计算")} · {step.ms} ms</small>
          </button>
        ))}
      </div>
      <div className="lab-verdict" data-warning={report.decision === "blocked"}>
        {report.decision === "blocked" && <strong>{t("已拦截")} · </strong>}{report.conclusion}
      </div>
      <div className="flex flex-wrap gap-5">
        {rows.length > 0 && <button className="mm-tab" aria-selected={tab === "result"} onClick={() => setTab("result")}>{t("研究结果")}</button>}
        {source && <button className="mm-tab" aria-selected={tab === "code"} onClick={() => setTab("code")}>{t("因子代码")}</button>}
        <button className="mm-tab" aria-selected={tab === "trace"} onClick={() => setTab("trace")}>{t("协作记录")}</button>
      </div>
      {tab === "result" && <>
        <small>{t("未来 {0} 日收益 · Rank IC 均值", [report.plan.horizon])}</small>
        <div className="overflow-x-auto">
          <table className="team-table">
            <thead><tr><th>{t("因子")}</th><th>{t("研究期")}</th><th>{t("验证期")}</th><th>{t("验证期有效日")}</th></tr></thead>
            <tbody>{rows.map((row) => <tr key={row.label}>
              <th>{row.label}</th><td>{num(row.train.rank_ic)}</td>
              <td><b>{num(row.test.rank_ic)}</b></td><td>{row.test.days}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {rows.some((row) => row.test.days > 0) && <div>
          <h3>{t("验证期每日 Rank IC")}</h3>
          <CurveOverlay label={t("验证期每日 Rank IC")} height={212}
            series={rows.map((row) => ({ name: row.label, points: row.test.series }))} />
        </div>}
        <small>{t("前 70% 用于研究，后 30% 用于验证。收益从 T+1 收盘算起，跨段标签剔除。相关性不等于投资收益。")}</small>
        <div className="flex flex-wrap items-center gap-2">
          <button className="mm-btn" disabled={checking} onClick={verify}>
            {checking ? t("处理中…") : t("原快照复核")}
          </button>
          <span role="status">{verification}</span>
        </div>
      </>}
      {tab === "code" && source && <>
        <div className="team-meta">
          <small>{t("输入为按交易日升序排列的收盘价表，每列一只股票。")}</small>
          <button className="mm-btn" onClick={() => save(source, prefix + ".py")}>{t("下载 Python")}</button>
        </div>
        <pre className="team-code"><code>{source}</code></pre>
        <small>{t("平台只计算通过语法树校验的白名单算子，不直接运行生成的脚本。")}</small>
      </>}
      {tab === "trace" && <>
        <ol className="team-log">{report.trace.map((step, i) => (
          <li key={i}>
            <b>{i + 1}. {names[step.role]}</b>
            <span>{step.engine === "model" ? "API" : t("本机计算")} · {step.ms} ms</span>
            {step.role === "planner" && <p>
              {report.plan.ideas.map((item) => item.factor + "(" + item.lookback + ")").join(" + ")}
              {" · "}{t("评价 {0} 日", [report.plan.horizon])}
            </p>}
            {step.note && <p>{step.note}</p>}
            {step.decision === "revise" && <small>{t("请求修正")}</small>}
          </li>
        ))}</ol>
        {report.checks?.map((checks, i) => <p key={i}>
          {rows[i]?.label ?? "#" + (i + 1)} · {Object.entries(checks).map(([key, pass]) => (pass ? "✓ " : "× ") + key).join("　")}
        </p>)}
        <small className="block break-all">{report.snapshot.start} → {report.snapshot.end} · SHA-256 {report.snapshot.id}</small>
      </>}
    </article>
  );
}

export function TeamPage() {
  const [data, setData] = useState<TeamOverview>();
  const [question, setQuestion] = useState(examples[0]);
  const [mode, setMode] = useState<TeamMode>("rules");
  const [universe, setUniverse] = useState<Universe>("csi300");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<TeamReport>();
  const [error, setError] = useState("");
  const snapshot = data?.snapshots.find((s) => s.universe === universe);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const index = await team.overview();
        const latest = index.history[0] && await team.report(index.history[0].id);
        if (!active) return;
        setData(index);
        setUniverse(latest?.snapshot.universe ?? index.snapshots[0]?.universe ?? "csi300");
        if (latest) { setReport(latest); setQuestion(latest.question); }
      } catch (reason) {
        if (active) setError(String(reason));
      }
    }
    void load();
    return () => { active = false; };
  }, []);

  async function perform(action?: () => Promise<TeamReport>) {
    setError("");
    setBusy(true);
    try {
      if (action) {
        const next = await action();
        setReport(next);
        setUniverse(next.snapshot.universe);
        setQuestion(next.question);
      }
      setData(await team.overview());
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mm lab min-h-0 flex-1 overflow-auto">
      <div className="mx-auto max-w-5xl space-y-4">
        <header className="team-meta"><h1>{t("协作研究室")}</h1><small>AlphaLab 03　/　LangGraph</small></header>
        <section className="lab-card space-y-3">
          <fieldset className="space-y-3" disabled={busy || !data}>
            <div className="team-meta">
              <select className="team-select" value={universe} aria-label={t("股票池")} onChange={(e) => setUniverse(e.target.value as Universe)}>
                {data?.snapshots.map((s) => <option key={s.id} value={s.universe}>{universeName(s.universe)}</option>)}
              </select>
              <div className="team-mode">
                <button aria-pressed={mode === "rules"} onClick={() => setMode("rules")}>{t("离线规则")}</button>
                <button aria-pressed={mode === "model"} onClick={() => setMode("model")}>{t("多智能体 API")}</button>
              </div>
            </div>
            <textarea className="team-question" aria-label={t("研究问题")} rows={3} maxLength={500}
              value={question} onChange={(e) => setQuestion(e.target.value)} />
            <div className="flex flex-wrap gap-2">
              {[t("动量与反转"),t("低波动"),t("均线与回撤")].map((label, i) =>
                <button key={label} className="team-example" onClick={() => setQuestion(examples[i])}>{label}</button>)}
            </div>
            <div className="team-meta">
              <small>{snapshot ? snapshot.start + " → " + snapshot.end : t("当前股票池还没有快照。")}</small>
              <button className="mm-btn mm-btn--primary" disabled={!snapshot || !question.trim() || (mode === "model" && !data?.model)}
                onClick={() => snapshot && perform(() => team.run(question, mode, snapshot))}>
                {busy ? t("处理中…") : t("开始研究")}　→
              </button>
            </div>
          </fieldset>
          {mode === "rules" ? <small>{t("离线解析固定表达，不调用模型。支持动量、反转、低波动、均线偏离和高点回撤。")}</small>
            : <div className="team-meta">
              <small>{data?.model ? data.model + " · " + t("将向模型发送问题、计划与代码，最多 5 次请求。行情留在本机。")
                : t("模型 API 留空。请在左侧「模型设置」填写后刷新配置。")}</small>
              <button className="mm-btn" onClick={() => perform()} disabled={busy}>{t("刷新配置")}</button>
            </div>}
          {error && <p className="text-danger" role="alert">{error}</p>}
        </section>
        {report && <TeamResult key={report.id} report={report} />}
        {data && data.history.length > 0 && <section className="lab-card">
          <h2>{t("最近报告")}</h2>
          {data.history.map((item) => <button key={item.id} disabled={busy} className="lab-history"
            onClick={() => perform(() => team.report(item.id))}>
            <span className="text-left break-all">{item.question}</span>
            <small>{item.mode === "model" ? "API" : t("离线规则")} · {new Date(item.created).toLocaleString()}</small>
          </button>)}
        </section>}
      </div>
    </main>
  );
}
