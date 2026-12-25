import { useEffect, useState } from "react";
import { usePickTask } from "./usePickTask";
import { affordable, modeName, type SelectionMode, defaultEntry, elapsed, priceLimit } from "../../api/picks";
import { useTradingFees } from "../../components/TradingFees";
import { styleNames, type Style } from "../../api/styles";
import { StylePreview } from "./StylePreview";
import "./automatic.css";

const styleNotes: Record<Style, string> = {
  adaptive: "根据沪深 300 近 20 日上涨股票占比调整权重。上涨面越广越偏成长，越窄越偏质量，价值动量占 20%。",
  quality: "参考巴菲特对资本回报与负债的关注。初筛用净资产收益率和低波动，AI 再核对负债、现金流和估值。",
  growth: "参考欧奈尔的增长和相对强势思路。要求营收和利润同比增长，再比较增速与 60 日涨幅。",
  value_momentum: "参考阿斯内斯等人的价值与动量研究。结合较低的正市盈率和 60 日相对强势，缺少当日估值时跳过。",
  classic: "保留原 V7 的 20 日涨幅、低波动和基本面等权排名。",
};

export function Automatic({
  disabled,
  opened,
  snapshot,
  date,
}: {
  disabled: boolean;
  opened: (id: string) => void;
  snapshot: string;
  date: string;
}) {
  const { task, begin, submitted, waiting, message, sending } = usePickTask("simulation");
  const { fees, fields } = useTradingFees(waiting || disabled);
  const [style, setStyle] = useState<Style>("adaptive");
  const [count, setCount] = useState(5);
  const [execution, setExecution] = useState(() => defaultEntry(new Date()));
  const [cap, changeCap] = useState(() => {
    try {
      return sessionStorage.getItem("alphalab.priceLimit") ?? "";
    } catch {
      return "";
    }
  });
  const limit = priceLimit(cap);
  function setCap(value: string) {
    changeCap(value);
    try {
      sessionStorage.setItem("alphalab.priceLimit", value);
    } catch {
      /* Storage is optional. */
    }
  }
  const [clock, tick] = useState(Date.now);
  const active = task?.status === "running";
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  const account = task?.result?.account;
  useEffect(() => {
    if (task && account && submitted.current === task.run) {
      submitted.current = "";
      opened(account);
    }
  }, [task, account, opened, submitted]);
  function create(mode: SelectionMode) {
    if (snapshot && !waiting && limit !== null && fees)
      void begin({ channel: "simulation", fees, count, mode, style, snapshot, max_price_fen: limit, execution });
  }
  const label = task ? modeName[task.mode] : "";
  return (
    <section className="auto-ten">
      <div>
        <h3>V7.0 · AI 选股与模拟</h3>
        <small>
          无需填条件。{date ? date + " 收盘数据" : "需载入行情"}用于排名，每次新建 1 万元模拟账户，每只预算{" "}
          {(10000 / count).toFixed(2)} 元。
        </small>
      </div>
      <div className="style-options">
        <label className="auto-cap">
          V7 选股风格
          <select disabled={waiting || disabled} value={style} onChange={(e) => setStyle(e.target.value as Style)}>
            {Object.entries(styleNames).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <small>{styleNotes[style]}</small>
      </div>
      <div className="auto-options">
        <label className="auto-cap">
          选股数量
          <select value={count} disabled={waiting} onChange={(e) => setCount(Number(e.target.value))}>
            {Array.from({ length: 10 }, (_, i) => (
              <option key={i} value={i + 1}>
                {i + 1} 只
              </option>
            ))}
          </select>
        </label>
        <label className="auto-cap">
          建仓方式
          <select
            disabled={waiting}
            value={execution}
            onChange={(e) => setExecution(e.target.value === "now" ? "now" : "close")}
          >
            <option value="now">盘中按现价买入</option>
            <option value="close">下一交易日收盘</option>
          </select>
        </label>
        <label className="auto-cap">
          每股上限
          <input
            aria-label="每股价格上限（元）"
            type="text"
            inputMode="decimal"
            disabled={waiting}
            value={cap}
            placeholder="不限"
            aria-invalid={limit === null}
            onChange={(e) => setCap(e.target.value)}
          />{" "}
          元
        </label>
        {fields}
        {style !== "classic" && fees && limit !== null && (
          <StylePreview
            key={JSON.stringify([snapshot, style, count, limit, fees])}
            input={{ snapshot, style, count, max_price_fen: limit, fees }}
            disabled={disabled || waiting}
          />
        )}
        <div className="auto-actions">
          {(["v7", "compare", "rules", "model"] as const).map((mode) => (
            <button
              key={mode}
              className={"mm-btn" + (mode === "v7" ? " mm-btn--primary" : "")}
              disabled={disabled || waiting || !snapshot || !fees || limit === null}
              onClick={() => create(mode)}
            >
              {mode === "v7" ? "V7 选 " + count + " 只并模拟" : mode === "compare" ? "A/B/C 对照实验" : modeName[mode]}
            </button>
          ))}
        </div>
      </div>
      <small className="auto-limit-note">
        风格只影响 V7 和对照实验的共同候选池。V7 综合行情、财务、估值与舆情，给出入选理由和退出条件。V7 和原版 AI
        各调用模型一次，对照实验调用两次，可能计费。
      </small>
      {limit === null ? (
        <p role="alert">每股上限为 0.01 至 999999.99 元，最多两位小数。</p>
      ) : (
        <small className="auto-limit-note">
          {execution === "now"
            ? fees &&
              "盘中按 100 股一手模拟，当前预算最多可买每股 " +
                affordable(count, fees).toFixed(2) +
                " 元的股票。未成交部分保留现金。"
            : "等待下一个交易日收盘再按复权份额建仓。"}
          {limit !== undefined && " 买入含滑点价格不得超过 " + (limit / 100).toFixed(2) + " 元。"}
        </small>
      )}
      <details>
        <summary>选股规则、对照实验与成交方式</summary>
        <p>
          新风格先筛选盈利和净资产收益率为正的沪深 300 成分股，再按各项百分位排名。经典等权、独立的纯规则和原版 AI
          还要求利润同比增长，按 20 日涨幅、低波动、基本面等权排名。与下方搜索条件独立。
        </p>
        <p>
          <a target="_blank" rel="noreferrer" href="https://www.berkshirehathaway.com/letters/2014ltr.pdf#page=22">
            质量稳健
          </a>
          用 70% 净资产收益率、30% 低波动。
          <a target="_blank" rel="noreferrer" href="https://www.williamoneil.com/what-we-do">
            成长强势
          </a>
          用 30% 利润增速、25% 营收增速、45% 的 60 日涨幅。
          <a
            target="_blank"
            rel="noreferrer"
            href="https://www.aqr.com/Insights/Research/Journal-Article/Value-and-Momentum-Everywhere"
          >
            价值动量
          </a>
          用 50% 低正市盈率、50% 的 60 日涨幅。 动态组合的成长权重为 10% 加上涨占比的六成，质量权重为 80%
          减去成长权重。指标和权重由 AlphaLab 设定，仅借鉴公开方法，不代表本人持仓或收益。
        </p>
        <p>
          V7 先检查每股上限与整手预算，再分析排名前 30 的候选。若近 20 日从高点回落达到 15% 或日波动率达到
          5%，风控会剔除。新闻和公告基于标题关键词，只作线索。可用的匿名指标与行业会发送给模型，不发送账户余额或新闻原文。
        </p>
        <p>
          A/B/C 各自使用 1 万元、同一候选池和建仓行情。A 按规则排名，B 用原版 AI，C 用 V7 多维分析。单独运行纯规则或原版
          AI 时沿用旧筛选方式，不提前排除买不起一手的股票。
        </p>
        <p>
          盘中模拟时段为交易日 09:30–11:30、13:00–14:57。报价可能延迟，超过 90 秒不成交。滑点 0.05%，涨幅达 10%
          不买入。收盘回撤达 20% 暂停。卖出需你确认。
        </p>
      </details>
      {message && <p role="alert">{message}</p>}
      {sending ? (
        <p role="status">正在提交模拟任务…</p>
      ) : (
        task && (
          <div className="selection-status" data-status={task.status}>
            <span>
              {active ? "进行中" : "上次任务"} ·{" "}
              {new Date(task.started).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })}
              {" · "}行情日 {task.day} · {label}
              {task.style && task.style !== "classic" ? " · " + styleNames[task.style] : ""}
              {task.max_price_fen ? " · 每股 ≤ " + (task.max_price_fen / 100).toFixed(2) + " 元" : ""}
            </span>
            {active && (
              <>
                <strong role="status">{task.stage}…</strong>
                <span>已用 {elapsed(task, clock)} 秒 · 可切换页面</span>
              </>
            )}
            {task.result?.removed && (
              <span>{task.result.removed === "trash" ? "该账户已移入回收站" : "该账户已永久删除"}</span>
            )}
            {account && (
              <>
                <strong>模拟账户已创建</strong>
                <button className="mm-btn" onClick={() => opened(account)}>
                  查看这次模拟 →
                </button>
              </>
            )}
            {task.status === "failed" && (
              <span role="alert">
                {task.stage}失败 · {elapsed(task, clock)} 秒 · {task.error}
              </span>
            )}
          </div>
        )
      )}
    </section>
  );
}
