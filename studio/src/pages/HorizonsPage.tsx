import { useEffect, useRef, useState } from "react";
import { api } from "../api/studio";
import { CurveOverlay } from "../components/widgets";
import { t } from "../i18n";

interface WindowScore {
  horizon: number;
  days: number;
  pairs: number;
  ic: number | null;
  rank_ic: number | null;
  positive: number | null;
  series: [string, number][];
}

interface Report {
  source: "synthetic" | "csv";
  start: string;
  end: string;
  days: number;
  instruments: number;
  windows: WindowScore[];
}

const endpoint = "/studio/horizons";
const decimal = (value: number | null) => value === null ? "—" : value.toFixed(4);
const percent = (value: number | null) => value === null ? "—" : (value * 100).toFixed(1) + "%";

function ScoreTable({ report }: { report: Report }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-right text-sm tabular-nums max-lg:text-xs [&_th]:px-1 [&_td]:px-1">
        <thead className="text-xs text-muted max-lg:leading-4">
          <tr>
            <th className="py-2 text-left">{t("评价周期")}</th>
            <th>{t("IC 均值")}</th><th>{t("Rank IC 均值")}</th>
            <th>{t("Rank IC 正值占比")}</th><th>{t("有效日期")}</th><th>{t("有效样本")}</th>
          </tr>
        </thead>
        <tbody>
          {report.windows.map((row) => (
            <tr key={row.horizon} className="border-t border-border">
              <th className="py-3 text-left font-medium">{t("{0} 日", [row.horizon])}</th>
              <td>{decimal(row.ic)}</td>
              <td className="font-semibold">{decimal(row.rank_ic)}</td>
              <td>{percent(row.positive)}</td>
              <td>{row.days}</td>
              <td>{row.pairs.toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function HorizonsPage() {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [sourceName, setSourceName] = useState("");
  const latest = useRef(0);

  async function load(file?: File) {
    const id = ++latest.current;
    setLoading(true);
    setError("");
    setReport(null);
    try {
      if (file && file.size > 4 * 1024 * 1024) throw new Error(t("文件不能超过 4 MB。"));
      const body = file ? new FormData() : undefined;
      if (file) body?.append("file", file);
      const next = await api<Report>(endpoint, body);
      if (id === latest.current) {
        setSourceName(file?.name ?? "");
        setReport(next);
      }
    } catch (reason) {
      if (id === latest.current) setError(String(reason));
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    return () => { latest.current += 1; };
  }, []);

  const lines = report?.windows.filter((row) => row.days).map((row) => ({
    name: t("{0} 日", [row.horizon]), points: row.series, hidden: row.horizon > 5,
  })) ?? [];
  if (lines.length && lines.every((line) => line.hidden)) lines[0].hidden = false;

  return (
    <main className="mm min-h-0 flex-1 overflow-auto rounded-2xl">
      <div className="mx-auto max-w-6xl space-y-4 px-3 py-5 lg:px-6 lg:py-7">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{t("因子周期分析")}</h1>
            <p className="mt-1 text-muted">{t("比较同一因子对不同持有期收益的预测能力")}</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <a className="text-accent underline" href={endpoint + "/example.csv"} download>{t("下载样例 CSV")}</a>
            <button className="mm-btn" disabled={loading} onClick={() => load()}>{t("使用样例")}</button>
            <label className="mm-btn mm-btn--primary relative cursor-pointer focus-within:ring-2">
              {t("导入 CSV")}
              <input className="absolute inset-0 w-full cursor-pointer opacity-0" type="file" accept=".csv"
                disabled={loading} onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  event.currentTarget.value = "";
                  if (file) void load(file);
                }} />
            </label>
          </div>
        </header>
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">{t("数据格式与计算口径")}</summary>
          <p className="mt-2">{t("UTF-8 CSV，最多 4 MB。列名为 date、instrument、close、factor。日期格式 YYYY-MM-DD，请使用一致复权口径的收盘价。")}</p>
          <p>{t("日期并集作为交易日历。按日计算因子与未来收益的相关性，Rank IC 先分别排名。仅保留至少 6 对有效样本且两侧都有变化的日期。")}</p>
          <p>{t("各周期独立剔除缺失样本和未结束区间。持有期可能重叠，相关性不代表策略收益。")}</p>
        </details>
        {loading && <p role="status">{t("正在计算…")}</p>}
        {error && <p role="alert" className="text-danger">{error}</p>}
        {report && (
          <>
            <section className="rounded-xl border border-border bg-surface px-3 py-4 lg:px-6">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                {report.source === "synthetic"
                  ? <span className="rounded bg-amber-50 px-2 py-1 text-amber-900">{t("合成样例 · 含预设信号，非真实行情")}</span>
                  : <span className="break-all font-medium">{t("本地 CSV")} · {sourceName}</span>}
                <span className="text-muted">{report.start} — {report.end}　{t("{0} 个日期 · {1} 个标的", [report.days, report.instruments])}</span>
              </div>
              <ScoreTable report={report} />
              <p className="mt-2 text-xs text-muted">{t("信号日 T，按 T+1 收盘价进入，T+1+N 收盘价退出。横线表示没有有效观测。")}</p>
            </section>
            <section className="rounded-xl border border-border bg-surface px-3 py-4 lg:px-6">
              <h2 className="text-base font-semibold">{t("每日 Rank IC")}</h2>
              {lines.length ? <CurveOverlay series={lines} height={240} label={t("每日 Rank IC")} />
                : <p className="mt-4 text-muted">{t("没有可比较的观测，请检查标的数量和日期范围。")}</p>}
            </section>
          </>
        )}
      </div>
    </main>
  );
}
