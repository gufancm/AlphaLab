import { useEffect, useState } from "react";
import { usePickTask } from "./usePickTask";
import {
  affordable,
  modeName,
  type SelectionMode,
  defaultEntry,
  elapsed,
  priceLimit,
  updateStatus,
} from "../../api/picks";
import "./automatic.css";

export function Automatic({
  disabled,
  opened,
  snapshot,
  date,
}: {
  disabled: boolean;
  opened: (id: string) => void;
  snapshot?: string;
  date?: string;
}) {
  const { task, begin, submitted, waiting, message, sending } = usePickTask("simulation");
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
  const [data, set] = useState<{ snapshot: string; end: string }>();
  const [dataError, fail] = useState("");
  const [clock, tick] = useState(Date.now);
  const active = task?.status === "running";
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  useEffect(() => {
    if (snapshot) return;
    let cancelled = false;
    const load = () =>
      updateStatus()
        .then((result) => {
          if (!cancelled) {
            set(result);
            fail("");
          }
        })
        .catch((e) => {
          if (!cancelled) fail(e.message);
        });
    void load();
    const timer = setInterval(load, 30000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [snapshot]);
  const digest = snapshot ?? data?.snapshot;
  const day = date ?? data?.end;
  const account = task?.result?.account;
  useEffect(() => {
    if (task && account && submitted.current === task.run) {
      submitted.current = "";
      opened(account);
    }
  }, [task, account, opened, submitted]);
  function create(mode: SelectionMode) {
    if (digest && !waiting && limit !== null)
      void begin({ channel: "simulation", count, mode, snapshot: digest, max_price_fen: limit, execution });
  }
  const label = task ? modeName[task.mode] : "";
  return (
    <section className="auto-ten">
      <div>
        <h3>V7.0 · AI 选股与模拟</h3>
        <small>
          无需填条件。{day ? day + " 收盘数据" : "需载入行情"}用于排名，每次新建 1 万元模拟账户，每只预算{" "}
          {(10000 / count).toFixed(2)} 元。
        </small>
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
        <div className="auto-actions">
          {(["v7", "compare", "rules", "model"] as const).map((mode) => (
            <button
              key={mode}
              className={"mm-btn" + (mode === "v7" ? " mm-btn--primary" : "")}
              disabled={disabled || waiting || !digest || limit === null}
              onClick={() => create(mode)}
            >
              {mode === "v7" ? "V7 选 " + count + " 只并模拟" : mode === "compare" ? "A/B/C 对照实验" : modeName[mode]}
            </button>
          ))}
        </div>
      </div>
      <small className="auto-limit-note">
        V7 综合大盘、行业、技术、基本面、估值、舆情和风险，给出入选理由和退出条件。V7 和原版 AI
        各调用模型一次，对照实验调用两次，可能计费。
      </small>
      {limit === null ? (
        <p role="alert">每股上限为 0.01 至 999999.99 元，最多两位小数。</p>
      ) : (
        <small className="auto-limit-note">
          {execution === "now"
            ? "盘中按 100 股一手模拟，当前预算最多可买每股 " +
              affordable(count).toFixed(2) +
              " 元的股票。未成交部分保留现金。"
            : "等待下一个交易日收盘再按复权份额建仓。"}
          {limit !== undefined && " 买入含滑点价格不得超过 " + (limit / 100).toFixed(2) + " 元。"}
        </small>
      )}
      <details>
        <summary>选股规则、对照实验与成交方式</summary>
        <p>
          从沪深 300 中筛出归母净利润、净资产收益率和利润同比增速均为正的股票。按 20
          日涨幅、低波动、基本面等权排名，基本面取净资产收益率和利润增速的平均百分位。与搜索框条件独立。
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
          盘中模拟时段为交易日 09:30–11:30、13:00–14:57。报价可能延迟，超过 90 秒不成交。单边费用 0.1%，滑点
          0.05%，涨幅达 10% 不买入。收盘回撤达 20% 暂停。卖出需你确认。
        </p>
      </details>
      {(dataError || message) && <p role="alert">{dataError || message}</p>}
      {sending ? (
        <p role="status">正在提交模拟任务…</p>
      ) : (
        task && (
          <div className="selection-status" data-status={task.status}>
            <span>
              {active ? "进行中" : "上次任务"} · {new Date(task.started).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })}
              {" · "}行情日 {task.day} · {label}
              {task.max_price_fen ? " · 每股 ≤ " + (task.max_price_fen / 100).toFixed(2) + " 元" : ""}
            </span>
            {active && (
              <>
                <strong role="status">{task.stage}…</strong>
                <span>已用 {elapsed(task, clock)} 秒 · 可切换页面</span>
              </>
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
