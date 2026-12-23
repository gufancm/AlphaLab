import { useState } from "react";
import type { Job } from "../../api/loop";
import { t } from "../../i18n";
import "./pilot.css";

const nodes = [
  { key: "plan", name: t("规划"), events: ["plan", "planner"] },
  { key: "coder", name: t("代码生成"), events: ["coder"] },
  { key: "audit", name: t("独立审查"), events: ["reviewer", "audit"] },
  { key: "trial", name: t("回测"), events: ["trial"] },
  { key: "reflect", name: t("反思与调整"), events: ["reflect", "optimizer", "hypothesis"] },
  { key: "validate", name: t("留出验证"), events: ["validate"] },
];

export function AgentFlow({ job }: { job: Job }) {
  const [focus, setFocus] = useState("");
  const node = nodes.find((n) => n.key === focus);
  const actual = job.running_role || job.phase;
  const log = job.trace.filter((e) => node?.events.includes(e.role));
  return (
    <>
      <div className="pv-flow" aria-label={t("协作路径")}>
        {nodes.map((n, i) => {
          const records = job.trace.filter((e) => n.events.includes(e.role));
          const hit = records.at(-1);
          const here = n.events.includes(actual);
          const active = job.status === "running" && here;
          const state = active ? "active" : hit && !hit.ok ? "fail" : hit ? "done" : "idle";
          return (
            <div className="contents" key={n.key}>
              {i > 0 && <span aria-hidden>→</span>}
              <button
                data-state={state}
                aria-pressed={focus === n.key}
                onClick={() => setFocus(focus === n.key ? "" : n.key)}
              >
                {n.name}
                <small>
                  {active
                    ? t("运行中")
                    : hit
                      ? hit.ok
                        ? hit.ms + " ms"
                        : t("失败")
                      : n.key === "coder" && job.rows.length > 0
                        ? t("模板生成")
                        : "—"}
                </small>
              </button>
            </div>
          );
        })}
      </div>
      {node && (
        <article className="pv-result">
          <h3>
            {node.name} · {log.length}
          </h3>
          {log.map((e, i) => (
            <small key={i}>
              {new Date(e.at).toLocaleTimeString()}　{e.role} · {e.ms} ms
              {e.tokens != null && " · " + e.tokens + " tokens"} {e.error}
            </small>
          ))}
          {focus === "reflect" &&
            job.rows.map((r) => (
              <p key={r.number}>
                V{r.number}　{r.note}
              </p>
            ))}
          {focus === "audit" &&
            job.rows.map((r) => (
              <p key={r.number}>
                V{r.number}　{r.review}
              </p>
            ))}
          {focus === "coder" && job.rows.at(-1)?.source && <pre className="team-code">{job.rows.at(-1)?.source}</pre>}
          {focus === "plan" && job.seed && (
            <p>
              {job.seed.ideas.map((i) => i.factor + " " + i.lookback + "d").join(" + ")} → {job.seed.horizon}d
            </p>
          )}
        </article>
      )}
      {job.references && job.references.length > 0 && (
        <details>
          <summary>
            {t("检索依据")} · {job.references.length}
          </summary>
          {job.references.map((r) => (
            <article className="pv-result" key={r.id + "-" + r.part}>
              <h3>
                {r.title} · #{r.part}
              </h3>
              <small>
                {r.method} · {r.score.toFixed(3)}
              </small>
              <p>{r.text}</p>
            </article>
          ))}
        </details>
      )}
    </>
  );
}
