import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import * as api from "../../api/pilot";
import type { Index, Citation, Kind, Fold, Stats } from "../../api/pilot";
import { pct, ratio } from "../../api/pilot";
import { t } from "../../i18n";

export type Task = (action: () => Promise<void>) => Promise<void>;
type Props = { data: Index; perform: Task };
const corpora: Record<Kind, string> = { reference: t("量化资料"), research: t("研究经验"), code: t("代码与错误") };
const options = Object.entries(corpora).map(([key, name]) => (
  <option key={key} value={key}>
    {name}
  </option>
));

export function Knowledge({ data, perform }: Props) {
  const [hits, setHits] = useState<Citation[]>();
  const [remote, setRemote] = useState(false);
  const [file, setFile] = useState(false);
  function search(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    perform(async () =>
      setHits(await api.search(String(form.get("text")), (form.get("kind") as Kind) || null, remote)),
    );
  }
  function upload(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const body = new FormData(form);
    perform(async () => {
      await api.add(
        file
          ? body
          : { kind: body.get("kind") as Kind, title: String(body.get("title")), text: String(body.get("text")) },
      );
      form.reset();
      setFile(false);
      setHits(undefined);
    });
  }
  return (
    <>
      <section className="lab-card space-y-3">
        <h2>{t("知识检索")}</h2>
        <form className="pv-row" onSubmit={search}>
          <select name="kind" aria-label={t("检索范围")}>
            <option value="">{t("全部资料")}</option>
            {options}
          </select>
          <input name="text" aria-label={t("检索内容")} required maxLength={500} defaultValue={t("低波动")} />
          <button className="mm-btn mm-btn--primary">{t("检索")}</button>
        </form>
        {data.embed ? (
          <label>
            <input type="checkbox" checked={remote} onChange={(e) => setRemote(e.target.checked)} />
            {t("允许向向量服务发送查询与最多 24 条片段")}
            {data.rerank && t("，并使用远程重排")}
          </label>
        ) : (
          <small>{t("本机 BM25 检索。向量与重排 API 未启用。")}</small>
        )}
        {hits?.length === 0 && <p>{t("没有匹配片段。请调整关键词或导入资料。")}</p>}
        {hits?.map((h) => (
          <article className="pv-result" key={h.kind + h.id + h.part}>
            <h3>{h.title}</h3>
            <small>
              {corpora[h.kind]} · #{h.part} · {h.method} · {h.score.toFixed(3)}
            </small>
            <p>{h.text}</p>
          </article>
        ))}
      </section>
      <section className="lab-card space-y-3">
        <h2>{t("导入研究资料")}</h2>
        <form className="space-y-3" onSubmit={upload}>
          <div className="pv-row">
            <select name="kind" aria-label={t("资料类别")}>
              {options}
            </select>
            <input name="title" placeholder={t("资料标题")} required maxLength={120} />
            <label>
              <input type="checkbox" checked={file} onChange={(e) => setFile(e.target.checked)} /> {t("上传文件")}
            </label>
          </div>
          {file ? (
            <input name="file" type="file" accept=".pdf,.md,.txt" required />
          ) : (
            <textarea
              name="text"
              className="team-question"
              required
              minLength={2}
              maxLength={60000}
              placeholder={t("粘贴研究笔记或代码经验")}
            />
          )}
          <div className="team-meta">
            <small>PDF · TXT · MD　≤ 3 MB / 60,000 {t("字")}</small>
            <button className="mm-btn">{t("保存到知识库")}</button>
          </div>
        </form>
        <small>{t("实验和代码由历史任务自动提供。手工导入的资料默认可检索，请勿包含密钥或留出期结果。")}</small>
        {data.docs.map((d) => (
          <div className="team-meta pv-result" key={d.id}>
            <span>
              {d.title} · {corpora[d.kind]}
            </span>
            <button
              className="mm-btn"
              onClick={() =>
                perform(async () => {
                  await api.toggle(d);
                  setHits(undefined);
                })
              }
            >
              {d.enabled ? t("停用") : t("启用")}
            </button>
          </div>
        ))}
      </section>
    </>
  );
}

export function Schedules({ data, perform }: Props) {
  const jobs = data.jobs.filter((j) => j.mode === "rules");
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    perform(async () => {
      await api.schedule(String(form.get("job")), String(form.get("time")));
    });
  }
  return (
    <>
      <section className="lab-card space-y-3">
        <h2>{t("每日研究计划")}</h2>
        <small>
          {t("按北京时间每日检查一次。只在快照更新后启动离线实验。服务需保持运行，不会自动下载行情或调用模型。")}
        </small>
        {jobs.length ? (
          <form className="pv-row" onSubmit={submit}>
            <select name="job" aria-label={t("研究模板")}>
              {jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.question} · {j.id.slice(0, 8)}
                </option>
              ))}
            </select>
            <input type="time" name="time" aria-label={t("检查时间")} required defaultValue="17:00" />
            <button className="mm-btn mm-btn--primary">{t("启用计划")}</button>
          </form>
        ) : (
          <Link to="/loop" className="mm-btn">
            {t("先完成离线研究")} →
          </Link>
        )}
      </section>
      {data.schedules.map((s) => (
        <section key={s.id} className="lab-card space-y-3">
          <div className="team-meta">
            <h2>
              {s.time}　{s.question}
            </h2>
            <span className="loop-badge">{s.enabled ? t("已启用") : t("已停用")}</span>
          </div>
          <p>
            {s.message} {s.checked && new Date(s.checked).toLocaleString()}
          </p>
          <div className="team-meta">
            {s.latest && (
              <Link className="mm-btn" to={"/loop?job=" + s.latest}>
                {s.latest.slice(0, 8)} · {s.status} →
              </Link>
            )}
            <button
              className="mm-btn"
              onClick={() =>
                perform(async () => {
                  await api.update(s, "run");
                })
              }
            >
              {t("立即重跑一次")}
            </button>
            <button
              className="mm-btn"
              onClick={() =>
                perform(async () => {
                  await api.update(s, s.enabled ? "disable" : "enable");
                })
              }
            >
              {s.enabled ? t("停用") : t("启用")}
            </button>
          </div>
        </section>
      ))}
    </>
  );
}

const metrics: [string, (s: Stats) => string | number][] = [
  [t("任务数"), (s) => s.jobs],
  [t("任务成功率"), (s) => ratio(s.completed, s.terminal)],
  [t("首次审查通过率"), (s) => ratio(s.first, s.audits)],
  [t("修复成功率"), (s) => ratio(s.repaired, s.retried)],
  [t("平均执行耗时"), (s) => (s.mean_ms == null ? "—" : s.mean_ms + " ms")],
  [t("复用轮次"), (s) => s.reused],
  [t("模型请求"), (s) => s.calls],
  ["Tokens", (s) => (s.unknown ? s.tokens + " + ?" : s.tokens)],
  [t("估算费用"), (s) => (s.cost == null ? "—" : s.cost)],
];

export function Evaluation({ data, perform }: Props) {
  const [folds, setFolds] = useState<Fold[]>();
  const [selected, select] = useState(data.jobs[0]?.id ?? "");
  return (
    <>
      <section className="lab-card space-y-3">
        <div className="team-meta">
          <h2>{t("执行质量")}</h2>
          <small>
            {data.db} · {data.queue}
          </small>
        </div>
        <div className="overflow-x-auto">
          <table className="team-table loop-table">
            <thead>
              <tr>
                <th>{t("最近 100 项")}</th>
                <th>{t("离线规则")}</th>
                <th>{t("单规划器")}</th>
                <th>{t("多智能体 API")}</th>
              </tr>
            </thead>
            <tbody>
              {metrics.map(([label, fn]) => (
                <tr key={label}>
                  <td>{label}</td>
                  {(["rules", "single", "team"] as const).map((k) => (
                    <td key={k}>{fn(data.evaluation[k])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>{t("成功率只统计已完成和失败任务。无样本显示横线。不同问题的历史统计不能直接证明某种模式更优。")}</small>
      </section>
      {data.jobs.length > 0 && (
        <section className="lab-card space-y-3">
          <h2>{t("滚动验证")}</h2>
          <p>{t("仅在研究期内，逐段用此前净收益从 5、20、60 日窗口选优，下一段检验，并与股票池等权基准比较。")}</p>
          <div className="pv-row">
            <select
              aria-label={t("研究模板")}
              value={selected}
              onChange={(e) => {
                select(e.target.value);
                setFolds(undefined);
              }}
            >
              {data.jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.question} · {j.id.slice(0, 8)}
                </option>
              ))}
            </select>
            <button className="mm-btn" onClick={() => perform(async () => setFolds(await api.validation(selected)))}>
              {t("运行验证")}
            </button>
          </div>
          {folds && (
            <div className="overflow-x-auto">
              <table className="team-table loop-table">
                <thead>
                  <tr>
                    {[t("验证期"), t("窗口"), t("此前收益"), t("验证收益"), t("等权基准"), t("最大回撤")].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {folds.map((f) => (
                    <tr key={f.start}>
                      <td>
                        {f.start} → {f.end}
                      </td>
                      <td>{f.window}</td>
                      <td>{pct(f.train)}</td>
                      <td>{pct(f.net)}</td>
                      <td>{pct(f.benchmark)}</td>
                      <td>{pct(f.drawdown)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}
