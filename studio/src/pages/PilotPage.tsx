import { useEffect, useState, useCallback, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import * as api from "../api/pilot";
import type { Account, Index, ManagedAccount, ManagementAction } from "../api/pilot";
import { t } from "../i18n";
import { AccountManager } from "./pilot/AccountManager";
import { AccountOverview, BookView, Ledger, OpenBook } from "./pilot/AccountView";
import { Knowledge, Schedules, Evaluation } from "./pilot/Tools";
import "./lab.css";
import "./team.css";
import "./loop.css";
import "./pilot/pilot.css";

const tabs = [t("模拟账户"), t("研究计划"), t("知识库"), t("评估中心")];

export function PilotPage() {
  const [params, setParams] = useSearchParams();
  const requestedAccount = params.get("account") || undefined;
  const initial = params.get("job") ?? "";
  const [tab, setTab] = useState(0);
  const [data, setData] = useState<Index>();
  const [selected, setSelected] = useState<Account>();
  const [create, setCreate] = useState(Boolean(initial));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const epoch = useRef(0);
  const reload = useCallback(async (uid?: string) => {
    const run = ++epoch.current;
    try {
      const result = await api.index();
      const id = uid && result.accounts.some((a) => a.id === uid) ? uid : result.accounts[0]?.id;
      const book = id ? await api.load(id) : undefined;
      if (run === epoch.current) {
        setData(result);
        setSelected(book);
      }
    } catch (e) {
      if (run === epoch.current) setError(String(e));
    }
  }, []);
  useEffect(() => {
    void reload(requestedAccount);
    return () => {
      epoch.current++;
    };
  }, [reload, requestedAccount]);
  const selectedId = selected?.id;
  useEffect(() => {
    if (busy || (!selected?.config.auto && tab !== 1)) return;
    const handle = setInterval(() => {
      if (!document.hidden) void reload(selectedId);
    }, 15000);
    return () => clearInterval(handle);
  }, [busy, selected?.config.auto, selectedId, tab, reload]);
  async function manage(action: ManagementAction, targets: ManagedAccount[]) {
    if (busy) return false;
    epoch.current++;
    setBusy(true);
    setError("");
    try {
      await api.manageAccounts(action, targets);
      const removed = new Set(targets.map((a) => a.id));
      const next =
        action === "restore"
          ? targets[0].id
          : action === "trash" && selectedId && removed.has(selectedId)
            ? data?.accounts.find((a) => !removed.has(a.id))?.id
            : selectedId;
      if (next !== selectedId) setSelected(undefined);
      if (requestedAccount && removed.has(requestedAccount)) {
        const updated = new URLSearchParams(params);
        if (next) updated.set("account", next);
        else updated.delete("account");
        setParams(updated, { replace: true });
      }
      await reload(next);
      return true;
    } catch (e) {
      setError(String(e));
      await reload(selectedId);
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function perform(task: () => Promise<void>) {
    if (busy) return;
    epoch.current++;
    setError("");
    setBusy(true);
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      await reload(selectedId);
      setBusy(false);
    }
  }
  async function bookAction(action: () => Promise<Account>) {
    if (busy) return;
    epoch.current++;
    setError("");
    setBusy(true);
    try {
      const result = await action();
      setCreate(false);
      setSelected(result);
      await reload(result.id);
    } catch (e) {
      setError(String(e));
      await reload(selectedId);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="mm lab loop-page pv min-h-0 flex-1 overflow-auto">
      <div className="mx-auto max-w-5xl space-y-4">
        <header className="team-meta">
          <h1>{t("模拟与监控")}</h1>
          <small>AlphaLab 07　/　{t("仅模拟，不连接券商")}</small>
        </header>
        <div className="team-meta">
          <nav className="loop-tabs">
            {tabs.map((label, i) => (
              <button
                key={label}
                disabled={busy}
                aria-pressed={i === tab}
                onClick={() => {
                  setTab(i);
                  setError("");
                }}
              >
                {label}
              </button>
            ))}
          </nav>
          <button
            className="mm-btn"
            disabled={busy}
            onClick={() => {
              setError("");
              void reload(selectedId);
            }}
          >
            {busy ? t("处理中…") : t("刷新")}
          </button>
        </div>
        {error && (
          <p role="alert" className="lab-verdict" data-warning="true">
            {error}
          </p>
        )}
        {data && (
          <fieldset className="space-y-4 min-w-0" disabled={busy}>
            {tab === 0 && (
              <>
                <AccountManager
                  accounts={data.accounts}
                  trash={data.trash ?? []}
                  current={selectedId}
                  select={(id) => bookAction(() => api.load(id))}
                  manage={manage}
                  resume={() => selected && bookAction(() => api.control(selected, "resume"))}
                />
                {selected ? (
                  <>
                    <AccountOverview book={selected} />
                    <Ledger key={selected.id} book={selected} />
                  </>
                ) : (
                  <Link className="mm-btn mm-btn--primary" to="/picks">
                    去智能选股创建模拟账户 →
                  </Link>
                )}
                <div className="team-meta">
                  <Link className="pv-link" to="/loop">
                    ↗ {t("自主研究")}
                  </Link>
                  {selected && (
                    <button className="mm-btn" onClick={() => setCreate(!create)}>
                      {create ? t("收起") : "+ 从研究新建账户"}
                    </button>
                  )}
                </div>
                {(create || !selected) && (
                  <section className="lab-card space-y-3">
                    <h2>{"从已有研究创建模拟账户"}</h2>
                    <OpenBook
                      jobs={data.jobs}
                      initial={initial}
                      submit={(config) => bookAction(() => api.open(config))}
                    />
                  </section>
                )}
                {selected && (
                  <BookView
                    key={selected.id}
                    book={selected}
                    select={(id) => bookAction(() => api.load(id))}
                    sell={(symbol) => bookAction(() => api.sell(selected, symbol))}
                    act={(a, n) => bookAction(() => api.control(selected, a, n))}
                  />
                )}
              </>
            )}
            {tab === 1 && <Schedules data={data} perform={perform} />}
            {tab === 2 && <Knowledge data={data} perform={perform} />}
            {tab === 3 && <Evaluation data={data} perform={perform} />}
          </fieldset>
        )}
      </div>
    </main>
  );
}
