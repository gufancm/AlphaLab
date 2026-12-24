import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { CurveOverlay } from "../../components/widgets";
import { chart, pct, factors, headlines } from "../../api/picks";
import type { Pick, Chart, Screen } from "../../api/picks";

function Candles({ symbol, snapshot }: { symbol: string; snapshot: string }) {
  const el = useRef<HTMLDivElement>(null);
  const [data, set] = useState<Chart>();
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    chart(symbol, snapshot)
      .then((d) => {
        if (live) set(d);
      })
      .catch((e) => {
        if (live) setError(e.message);
      });
    return () => {
      live = false;
    };
  }, [symbol, snapshot]);
  useEffect(() => {
    if (!el.current || !data?.bars.length) return;
    const plot = echarts.init(el.current);
    const obs = new ResizeObserver(() => plot.resize());
    obs.observe(el.current);
    plot.setOption({
      animation: false,
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { top: 10, bottom: 88, left: 50, right: 15 },
        { bottom: 28, height: 46, left: 50, right: 15 },
      ],
      xAxis: [0, 1].map((gridIndex) => ({
        type: "category",
        gridIndex,
        data: data.days,
        axisLabel: { show: !!gridIndex, formatter: (day: string) => day.slice(5) },
      })),
      yAxis: [0, 1].map((gridIndex) => ({
        type: "value",
        gridIndex,
        scale: true,
        axisLabel: { show: !gridIndex },
        splitLine: { lineStyle: { color: "#e4ebe7" } },
      })),
      series: [
        {
          name: "复权走势",
          type: "candlestick",
          data: data.bars.map((b) => b.slice(0, 4)),
          itemStyle: { color: "#cc5546", color0: "#158266", borderColor: "#cc5546", borderColor0: "#158266" },
        },
        {
          name: "成交量（复权）",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: data.bars.map((b) => ({ value: b[4], itemStyle: { color: b[1] >= b[0] ? "#e8a798" : "#85beab" } })),
        },
      ],
    });
    return () => {
      obs.disconnect();
      plot.dispose();
    };
  }, [data]);
  if (!data) return <p>{error || "读取行情中…"}</p>;
  if (!data.days.length) return <p>该股近期无行情。</p>;
  return (
    <div>
      <h3>
        近 {data.days.length} 日{data.bars.length ? " K 线与成交量" : "收盘走势"}
      </h3>
      <small>
        首日复权收盘记作 100，图中数值不代表实际股价。{!data.bars.length && "缺少匹配的完整日线，仅显示收盘走势。"}
      </small>
      {data.bars.length ? (
        <div ref={el} role="img" aria-label="日K线与成交量" style={{ height: 248 }} />
      ) : (
        <CurveOverlay
          height={210}
          series={[{ name: "复权走势", points: data.days.map((d, i) => [d, data.line[i]]) }]}
        />
      )}
    </div>
  );
}

function Headlines({ symbol, snapshot }: { symbol: string; snapshot: string }) {
  const [items, setItems] = useState<Pick["news"]>(null);
  const [loading, setLoading] = useState(false);
  const [error, fail] = useState("");
  async function load() {
    setLoading(true);
    fail("");
    try {
      setItems(await headlines(symbol, snapshot));
    } catch (e) {
      fail(e instanceof Error ? e.message : "新闻获取失败。");
    } finally {
      setLoading(false);
    }
  }
  return (
    <section className="mt-4">
      <div className="pk-flex">
        <h3>相关新闻 · 标题情绪</h3>
        <button className="pk-link" disabled={loading} onClick={load}>
          {loading ? "读取中…" : items ? "刷新新闻 ↗" : "获取新闻 ↗"}
        </button>
      </div>
      <small>
        从新浪财经个股新闻前 3 页查找快照日及之前 60 天内最多 6 条。标签来自标题关键词，可能误判或与该公司无直接关系。
      </small>
      {error && (
        <p className="pk-warn" role="alert">
          {error}
        </p>
      )}
      {items?.length === 0 && <p>没有找到与快照日期匹配的新闻。</p>}
      {items?.map((a) => (
        <a className="pk-article" key={a.url} href={a.url} target="_blank" rel="noreferrer">
          <small>{a.day}</small>
          <span className={a.tag === "偏消极" ? "pk-warn" : ""}>{a.tag}</span>
          {a.title} ↗
        </a>
      ))}
    </section>
  );
}

export function Evidence({
  item: p,
  screen: s,
  load,
  busy,
}: {
  item: Pick;
  screen: Screen;
  load: () => void;
  busy: boolean;
}) {
  const r = p.report;
  return (
    <section className="pk-evidence">
      <div className="pk-flex">
        <h2>
          {p.name} <small>{p.symbol}</small>
        </h2>
        <a href={"https://quote.eastmoney.com/" + p.symbol.toLowerCase() + ".html"} target="_blank" rel="noreferrer">
          东方财富行情 ↗
        </a>
      </div>
      <p className="lab-verdict">
        {p.score == null ? "未满足当前筛选条件或缺少数据" : "匹配分 " + p.score.toFixed(1) + "，各项等权平均"}　
        {s.strategy.factors.map((k) => factors[k] + " " + (p.breakdown[k]?.toFixed(1) ?? "—")).join("　·　")}
      </p>
      <div className="pk-pair">
        <Candles key={s.snapshot + p.symbol} symbol={p.symbol} snapshot={s.snapshot} />
        <div>
          <h3>
            {s.period} 财报 · {r?.industry || "行业未知"}
          </h3>
          {r ? (
            <>
              <div className="pk-metrics">
                <div>
                  净利润同比<b>{pct(r.growth)}</b>
                </div>
                <div>
                  营收同比<b>{pct(r.revenue)}</b>
                </div>
                <div>
                  净资产收益率<b>{pct(r.roe, false)}</b>
                </div>
                <div>
                  归母净利润<b>{r.profit == null ? "—" : (r.profit / 1e8).toFixed(2) + " 亿"}</b>
                </div>
              </div>
              <small>东方财富 · {r.notice} 披露，报告期累计值</small>
            </>
          ) : (
            <p>没有匹配的财报，请更新财报数据。</p>
          )}
          <h3 className="mt-4">风险提示</h3>
          <p className={p.risks.length ? "pk-warn" : ""}>
            {p.risks.join(" · ") || "现有数据未触发预设阈值，仍可能发生亏损。"}
          </p>
          <small>检查近 21 日高点跌幅、日波动、亏损、利润下滑和已加载的公告。</small>
        </div>
      </div>
      <div className="pk-flex">
        <h3>公告情绪线索 · 近 60 天</h3>
        <button disabled={busy} className="pk-link" onClick={load}>
          {p.news ? "更新公告" : "获取公告"} ↗
        </button>
      </div>
      <small>点击后向东方财富查询该股最近 10 条公告。仅按标题关键词分类，未解读正文，不参与排名。</small>
      {p.news?.length === 0 && <p>区间内未返回公告。</p>}
      {p.news?.map((a) => (
        <a className="pk-article" key={a.url} href={a.url} target="_blank" rel="noreferrer">
          <small>{a.day}</small>
          <span className={a.tag === "需核实" ? "pk-warn" : ""}>{a.tag}</span>
          {a.title} ↗
        </a>
      ))}
      <Headlines key={s.snapshot + p.symbol} symbol={p.symbol} snapshot={s.snapshot} />
    </section>
  );
}

export function History({ screen: s, start, busy }: { screen: Screen; start: () => void; busy: boolean }) {
  const h = s.history;
  if (!h)
    return (
      <section className="pk-section">
        {s.question
          ? "历史有效样本不足。"
          : "暂时没有逐日可用的历史财报，无法验证纯基本面排名。可改选强势低波查看历史表现。"}
      </section>
    );
  const series = ["价格规则", "同期成分等权"].map((name, i) => ({
    name,
    bold: !i,
    points: h.curves.map((row) => [row[0], row[i + 1]] as [string, number]),
  }));
  return (
    <section className="pk-section">
      <h2>过去按这套价格规则选股，结果如何？</h2>
      {s.strategy.factors.includes("quality") && (
        <p className="pk-warn">本页只验证价格条件，未使用基本面筛选，结果不能代表完整策略。</p>
      )}
      <p>
        从 {h.curves[0][0]} 到 {s.end}，每 5 个交易日用当时的数据重选 {s.strategy.count} 只，等额分配。共 {h.periods}{" "}
        期，其中 {h.wins} 期盈利。
      </p>
      <div className="pk-metrics">
        <div>
          模拟净收益<b>{pct(h.change)}</b>
        </div>
        <div>
          同期全部成分等权<b>{pct(h.benchmark)}</b>
        </div>
        <div>
          从高点最多跌去<b>{pct(h.drawdown, false)}</b>
        </div>
        <div>
          每 100 元最后剩下<b>{h.curves[h.curves.length - 1][1].toFixed(2)} 元</b>
        </div>
      </div>
      <CurveOverlay series={series} height={260} />
      <p>
        回测就是用过去的行情模拟执行规则。每天收盘后计算信号，下一交易日收盘模拟买入，持有 5 日后卖出。两组均按买卖各
        0.1% 计费。基准是成分股等权组合，与沪深 300 指数权重不同。
      </p>
      <small>
        进场缺价保留现金，之后缺价沿用上次价格。全池共 {h.missing}{" "}
        个股票持有期涉及缺价。未模拟涨跌停、整手和冲击成本。历史表现不能预测未来。
      </small>
      <div className="pk-flex mt-4">
        <button disabled={busy} className="mm-btn mm-btn--primary" onClick={start}>
          深入研究价格规则 →
        </button>
        <small>启动 1 轮本地研究，完成后可转入模拟账户。研究页使用独立的组合设置。</small>
      </div>
    </section>
  );
}
