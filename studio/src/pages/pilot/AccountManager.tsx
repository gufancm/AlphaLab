import { useState } from "react";
import { money, type ManagedAccount, type ManagementAction } from "../../api/pilot";
import "./accountManager.css";

type Panel = "accounts" | "trash";
type Pending = { action: ManagementAction; targets: ManagedAccount[] };
type Props = {
  accounts: ManagedAccount[];
  trash: ManagedAccount[];
  current?: string;
  select: (id: string) => void;
  manage: (action: ManagementAction, targets: ManagedAccount[]) => Promise<boolean>;
  resume: () => void;
};

const status = { active: "模拟中", paused: "已暂停", archived: "已归档" };
const actionName = { trash: "移入回收站", restore: "恢复账户", purge: "永久删除" };
const stamp = (date: string) => new Date(date).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
const name = (a: ManagedAccount) => a.label + " · 编号 " + a.id.slice(0, 6);

export function AccountManager({ accounts, trash, current, select, manage, resume }: Props) {
  const [panel, setPanel] = useState<Panel>();
  const [pending, ask] = useState<Pending>();
  const [checked, check] = useState<string[]>([]);
  const [filter, search] = useState("");
  const [notice, notify] = useState("");
  const selected = accounts.find((a) => a.id === current);
  const bin = panel === "trash";
  const source = bin ? trash : accounts;
  const query = filter.trim().toLowerCase();
  const visible = source.filter((a) =>
    (name(a) + " " + status[a.status] + " " + a.universe).toLowerCase().includes(query),
  );
  const batch = visible.filter((a) => checked.includes(a.id));
  const all = visible.length > 0 && batch.length === visible.length;
  function togglePanel(next: Panel) {
    setPanel(panel === next ? undefined : next);
    check([]);
    ask(undefined);
    search("");
    notify("");
  }
  function request(action: ManagementAction, targets: ManagedAccount[]) {
    if (!targets.length) return;
    notify("");
    ask({ action, targets });
  }
  async function confirm() {
    if (!pending) return;
    const { action, targets } = pending;
    const ok = await manage(action, targets);
    ask(undefined);
    check([]);
    if (!ok) return;
    notify(
      action === "trash"
        ? "已移入回收站，可随时恢复。"
        : action === "purge"
          ? "已永久删除所选账户。"
          : "已恢复所选账户。原运行账户已暂停，可点「恢复模拟」继续。",
    );
    if (action === "restore") setPanel(undefined);
  }
  return (
    <section className="lab-card account-manager" aria-label="模拟账户管理">
      <div className="am-bar">
        <label>
          模拟账户
          <select
            aria-label="模拟账户"
            className="team-select"
            value={selected?.id ?? ""}
            disabled={!accounts.length || !!pending}
            onChange={(e) => {
              notify("");
              select(e.target.value);
            }}
          >
            {!selected && (
              <option value="" disabled>
                {accounts.length ? "请选择账户" : "暂无账户"}
              </option>
            )}
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.label} · 创建于 {stamp(a.created)} · {status[a.status]}
              </option>
            ))}
          </select>
        </label>
        {selected?.status === "paused" && (
          <button className="mm-btn" disabled={!!pending} onClick={resume}>
            恢复模拟
          </button>
        )}
        {selected && (
          <button className="mm-btn am-danger" disabled={!!pending} onClick={() => request("trash", [selected])}>
            删除当前账户
          </button>
        )}
        <button className="mm-btn" aria-expanded={panel === "accounts"} onClick={() => togglePanel("accounts")}>
          批量管理 ({accounts.length})
        </button>
        <button className="mm-btn" aria-expanded={bin} onClick={() => togglePanel("trash")}>
          回收站 ({trash.length})
        </button>
      </div>
      {selected && (
        <small>
          账户编号 {selected.id.slice(0, 6)} · 创建于 {stamp(selected.created)} · 本金 ¥{money(selected.capital)} · 持仓{" "}
          {selected.held} 只 · 已结算至 {selected.asof}
        </small>
      )}
      {notice && (
        <div className="am-notice" role="status">
          {notice}
        </div>
      )}
      {pending ? (
        <div className="am-confirm" role="group" aria-label="确认账户操作">
          <strong>
            {actionName[pending.action]} · {pending.targets.length} 个账户
          </strong>
          <div className="am-targets">
            {pending.targets.map((a) => (
              <div key={a.id}>
                {name(a)}　持仓 {a.held} 只
              </div>
            ))}
          </div>
          <p>
            {pending.action === "trash"
              ? "账户将停止跟踪，持仓和流水保留在回收站。其他账户不受影响。"
              : pending.action === "restore"
                ? "恢复账户和原有记录。原运行账户将以暂停状态恢复，已归档账户仍保持归档。"
                : "将彻底清除所选模拟账户的持仓、流水、复核和收益记录。此操作无法撤销。"}
          </p>
          <div className="am-bar">
            <button className="mm-btn" onClick={() => ask(undefined)}>
              取消
            </button>
            <button
              className={"mm-btn " + (pending.action === "restore" ? "mm-btn--primary" : "am-confirm-danger")}
              onClick={confirm}
            >
              确认{actionName[pending.action]}
            </button>
          </div>
        </div>
      ) : (
        panel && (
          <div className="am-list">
            <div className="am-bar">
              <input
                type="search"
                value={filter}
                placeholder="搜索账户名称、编号或状态"
                aria-label="搜索模拟账户"
                onChange={(e) => {
                  search(e.target.value);
                  check([]);
                }}
              />
              <label>
                <input
                  type="checkbox"
                  checked={all}
                  disabled={!visible.length}
                  onChange={() => check(all ? [] : visible.map((a) => a.id))}
                />
                全选当前列表
              </label>
              <span>已选 {batch.length}</span>
              {bin && (
                <button className="mm-btn" disabled={!batch.length} onClick={() => request("restore", batch)}>
                  恢复所选
                </button>
              )}
              <button
                className="mm-btn am-danger"
                disabled={!batch.length}
                onClick={() => request(bin ? "purge" : "trash", batch)}
              >
                {bin ? "永久删除所选" : "删除所选"}
              </button>
              <button className="mm-btn" onClick={() => togglePanel(panel)}>
                收起
              </button>
            </div>
            <div className="am-rows">
              {visible.map((a) => (
                <div className="am-row" key={a.id}>
                  <label>
                    <input
                      type="checkbox"
                      aria-label={"选择 " + name(a)}
                      checked={checked.includes(a.id)}
                      onChange={(e) => check(e.target.checked ? [...checked, a.id] : checked.filter((k) => k !== a.id))}
                    />
                    <span>
                      <b>{name(a)}</b>
                      <small>
                        {bin && a.deleted_at ? "删除于 " + stamp(a.deleted_at) : "创建于 " + stamp(a.created)} ·{" "}
                        {status[a.status]} · 本金 ¥{money(a.capital)} · 持仓 {a.held} 只
                      </small>
                    </span>
                  </label>
                  {bin ? (
                    <button className="mm-btn" onClick={() => request("restore", [a])}>
                      恢复
                    </button>
                  ) : (
                    <button
                      className="mm-btn"
                      disabled={a.id === current}
                      onClick={() => {
                        select(a.id);
                        togglePanel(panel);
                      }}
                    >
                      {a.id === current ? "当前账户" : "查看"}
                    </button>
                  )}
                  <button className="mm-btn am-danger" onClick={() => request(bin ? "purge" : "trash", [a])}>
                    {bin ? "永久删除" : "删除"}
                  </button>
                </div>
              ))}
              {!visible.length && <small>{query ? "没有匹配的账户。" : bin ? "回收站为空。" : "暂无模拟账户。"}</small>}
            </div>
          </div>
        )
      )}
    </section>
  );
}
