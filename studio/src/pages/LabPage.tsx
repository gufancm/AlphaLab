import { useEffect, useState } from "react";
import * as lab from "../api/lab";
import type { Factor, Overview, Plan, Report, Segment, Universe } from "../api/lab";
import { CurveOverlay } from "../components/widgets";
import { t } from "../i18n";
import "./lab.css";

const universes = { csi300: t("沪深 300 · 历史成分"), sample16: t("固定 16 股 · 对照") };
const factors = { momentum: t("价格动量"), reversal: t("价格反转"), low_vol: t("低波动") };
const verdicts = {
  changed: t("验证期与研究期的 Rank IC 均值方向相反"),
  positive: t("两个区间的 Rank IC 均值都为正"),
  negative: t("两个区间的 Rank IC 均值都为负"),
  insufficient: t("有效日期少于 30 天，暂不判断方向"),
  neutral: t("至少一个区间的 Rank IC 均值为零"),
  blocked: t("复核未通过，已阻止分段评价"),
};
const nodes: Record<string, string> = {
  plan_run: t("划分时间"), compute: t("计算因子"), review: t("复核信号"),
  evaluate: t("分段评价"), report: t("生成报告"),
};
const checks: Record<string, string> = {
  calendar: t("日历有序且唯一"), prefix: t("两个截点的历史信号复算一致"),
  aligned: t("标的与日期对齐"), finite: t("无无穷值"),
};
const decimal = (v: number | null) => v === null ? "—" : v.toFixed(4);
const describe = (p: Plan) => t("{0} 日{1} · 评价 {2} 日", [p.lookback, factors[p.factor], p.horizon]);
const localTime = (iso: string) => new Date(iso).toLocaleString(undefined, { hour12: false });

function downloadReport(report: Report) {
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "alphalab-" + report.id.slice(0, 8) + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function Metrics({ title, row }: { title: string; row: Segment }) {
  return (
    <div className="lab-metric">
      <div className="flex flex-wrap justify-between gap-1">
        <strong>{title}</strong><span>{row.start} → {row.end}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-baseline gap-2">
        <b>{decimal(row.rank_ic)}</b><span>Rank IC</span>
      </div>
      <div className="flex flex-wrap gap-x-3">
        <span>IC {decimal(row.ic)}</span>
        <span>{t("{0} 个有效日", [row.days])}</span>
        <span>{t("{0} 对样本", [row.pairs.toLocaleString()])}</span>
      </div>
    </div>
  );
}

function StudyResult({ report, busy, onReplay }: { report: Report; busy: boolean; onReplay: () => void }) {
  const { snapshot, train, test, verdict, plan } = report;
  return (
    <article className="lab-card space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2>{describe(plan)}</h2>
          <small>{universes[snapshot.universe]} · {snapshot.end} · {localTime(report.created)}</small>
        </div>
        <div className="flex gap-2">
          <button className="mm-btn" disabled={busy} onClick={onReplay}>{t("原快照复跑")}</button>
          <button className="mm-btn" onClick={() => downloadReport(report)}>{t("导出报告")}</button>
        </div>
      </div>
      <div className="lab-verdict" data-warning={verdict === "blocked" || verdict === "changed"}>
        {verdicts[verdict]}
      </div>
      {train && test && (
        <>
          <div className="lab-metrics">
            <Metrics row={train} title={t("研究期 · 前 70%")} />
            <Metrics row={test} title={t("验证期 · 后 30%")} />
          </div>
          <div>
            <h3>{t("每日 Rank IC")}</h3>
            <CurveOverlay label={t("每日 Rank IC")} height={225} series={[
              { name: t("研究期"), points: train.series },
              { name: t("验证期"), points: test.series },
            ]} />
          </div>
        </>
      )}
      <details>
        <summary>{t("查看复核结果与数据来源")} · {snapshot.id.slice(0, 10)}</summary>
        <ul className="my-2">
          {Object.entries(report.checks).map(([key, pass]) =>
            <li key={key}>{pass ? "✓" : "×"} {checks[key]}</li>)}
        </ul>
        <p>{t("缺失收盘价 {0} 条。未向前填充。", [snapshot.missing])}</p>
        <p className="break-all">{snapshot.source}</p>
        <p className="break-all">SHA-256 · {snapshot.id}</p>
        <p>{t("涉及标的")} · {snapshot.tickers.join(", ")}</p>
      </details>
      <div className="lab-trace">
        {report.trace.map((step) => <span key={step.name}>{nodes[step.name]} · {step.ms} ms</span>)}
      </div>
    </article>
  );
}

export function LabPage() {
  const [index, setIndex] = useState<Overview>({ runs: [], snapshots: [] });
  const [universe, setUniverse] = useState<Universe>("csi300");
  const [plan, setPlan] = useState<Plan>({ factor: "momentum", lookback: 20, horizon: 5 });
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const source = index.snapshots.find((s) => s.universe === universe);

  useEffect(() => {
    let live = true;
    async function initial() {
      try {
        const data = await lab.overview();
        if (!live) return;
        setIndex(data);
        const latest = data.runs[0];
        if (latest) {
          const saved = await lab.getReport(latest.id);
          if (live) {
            setReport(saved);
            setPlan(saved.plan);
            setUniverse(saved.snapshot.universe);
          }
        } else if (data.snapshots.length) setUniverse(data.snapshots[0].universe);
      } catch (reason) {
        if (live) setError(String(reason));
      } finally {
        if (live) setBusy(false);
      }
    }
    void initial();
    return () => { live = false; };
  }, []);

  async function perform(action: () => Promise<Report | void>) {
    setBusy(true);
    setError("");
    try {
      const result = await action();
      if (result) {
        setReport(result);
        setPlan(result.plan);
        setUniverse(result.snapshot.universe);
      }
      setIndex(await lab.overview());
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mm lab min-h-0 flex-1 overflow-auto">
      <div className="mx-auto max-w-6xl space-y-4">
        <header className="flex flex-wrap items-center justify-between gap-2">
          <h1>{t("因子研究实验室")}</h1>
          <small>{t("LangGraph 规则流程 · 无模型调用")}</small>
        </header>
        <section className="lab-card">
          <fieldset className="lab-controls" disabled={busy}>
            <label>{t("股票池")}
              <select value={universe} onChange={(e) => setUniverse(e.target.value as Universe)}>
                <option value="csi300">{universes.csi300}</option>
                <option value="sample16">{universes.sample16}</option>
              </select>
            </label>
            <label>{t("因子")}
              <select value={plan.factor} onChange={(e) => setPlan({ ...plan, factor: e.target.value as Factor })}>
                {Object.entries(factors).map(([key, name]) => <option value={key} key={key}>{name}</option>)}
              </select>
            </label>
            <label>{t("回看期")}
              <select value={plan.lookback} onChange={(e) => setPlan({ ...plan, lookback: +e.target.value })}>
                {[5, 10, 20, 60].map((n) => <option value={n} key={n}>{t("{0} 日", [n])}</option>)}
              </select>
            </label>
            <label>{t("评价周期")}
              <select value={plan.horizon} onChange={(e) => setPlan({ ...plan, horizon: +e.target.value })}>
                {[1, 5, 10, 20].map((n) => <option value={n} key={n}>{t("{0} 日", [n])}</option>)}
              </select>
            </label>
            <button className="mm-btn mm-btn--primary" disabled={!source}
              onClick={() => source && perform(() => lab.study(plan, source))}>
              {busy ? t("处理中…") : t("运行研究")}
            </button>
          </fieldset>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            {source ? <small>{universe === "csi300" ? "Qlib" : t("腾讯行情")} · {source.start} → {source.end} ·
              {" "}{t("{0} 个交易日，期末 {1} 只", [source.sessions, source.latest_count])}</small>
              : <small>{t("当前股票池还没有快照。")}</small>}
            {universe === "sample16" && <button className="mm-btn" disabled={busy}
              onClick={() => perform(async () => { await lab.refresh(); })}>{t("更新 16 股行情")}</button>}
          </div>
          <details className="mt-2">
            <summary>{t("因子定义与验证方法")}</summary>
            <p>{t("动量为回看期涨跌幅，反转取其相反数，低波动取日收益样本标准差的相反数。沪深 300 仅在信号日按历史成分筛选；16 股固定样本不能代表全市场。")}</p>
            <p>{t("收益从 T+1 收盘算至 T+1+N 收盘。跨越分界的标签剔除，验证段可使用过去价格。Rank IC 是每日因子与后续收益的秩相关，不是净值收益。")}</p>
            <p>{t("持有期可能重叠。反复调参会削弱验证期的独立性。结果不含显著性检验或成交模拟。")}</p>
          </details>
        </section>
        {error && <p role="alert" className="text-danger">{error}</p>}
        {report && <StudyResult report={report} busy={busy} onReplay={() => perform(() => lab.replay(report.id))} />}
        {!report && !busy && <p>{t("选择参数，运行首个研究。")}</p>}
        {index.runs.length > 0 && <section className="lab-card">
          <h2>{t("最近报告")}</h2>
          {index.runs.map((run) => (
            <button key={run.id} className="lab-history" disabled={busy}
              onClick={() => perform(() => lab.getReport(run.id))}>
              <span>{describe(run.plan)}</span><small>{localTime(run.created)} · {run.id.slice(0, 6)}</small>
            </button>
          ))}
        </section>}
      </div>
    </main>
  );
}
