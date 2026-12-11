"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiDownload, setToken } from "./api";

type Tab = "home" | "dashboards" | "sources" | "metrics" | "ask" | "reports" | "alerts" | "activity" | "settings";
const card = { background: "#fff", borderRadius: 8, padding: 16, boxShadow: "0 1px 3px #0001", marginBottom: 16 } as const;

const safeGet = (k: string) => { try { return sessionStorage.getItem(k); } catch { return null; } };
const safeSet = (k: string, v: string) => { try { sessionStorage.setItem(k, v); } catch { /* private mode */ } };
const rand = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");

function Auth({ onAuthed }: { onAuthed: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("register");
  const [f, setF] = useState({ organisation: "", email: "", password: "", code: "", about: "", accept: false });
  const [needCode, setNeedCode] = useState(false);
  const [err, setErr] = useState("");
  const authed = useRef(onAuthed); authed.current = onAuthed;
  const [sso, setSso] = useState<{ issuer: string; client_id: string } | null>(null);
  const [invite, setInvite] = useState<{ token: string; email: string; role: string; organisation: string; existing_account: boolean } | null>(null);
  useEffect(() => {
    api("/auth/oidc/config").then(c => { if (c.enabled) setSso(c); }).catch(() => {});
    const q = new URLSearchParams(window.location.search).get("invite");
    if (q) api(`/auth/invitation?token=${encodeURIComponent(q)}`).then(i => setInvite({ token: q, ...i })).catch(e => setErr(e.message));
    // Returning from the identity provider: the ID token is in the address fragment.
    const h = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    if (h.get("id_token")) {
      const idToken = h.get("id_token")!, state = h.get("state");
      window.history.replaceState(null, "", window.location.pathname);
      if (state && state === safeGet("sso_state")) {
        api("/auth/oidc/exchange", { method: "POST", body: JSON.stringify({ id_token: idToken, nonce: safeGet("sso_nonce") || undefined }) })
          .then(r => { setToken(r.token); authed.current(); }).catch(e => setErr(e.message));
      } else setErr("Sign-in could not be verified. Please try again.");
    } else if (h.get("error")) { window.history.replaceState(null, "", window.location.pathname); setErr(h.get("error_description") || "Sign-in was cancelled."); }
  }, []);
  const startSso = () => {
    if (!sso) return;
    const state = rand(), nonce = rand();
    safeSet("sso_state", state); safeSet("sso_nonce", nonce);
    const base = sso.issuer.replace(/\/v2\.0\/?$/, "");
    const u = new URL(`${base}/oauth2/v2.0/authorize`);
    u.search = new URLSearchParams({ client_id: sso.client_id, response_type: "id_token", response_mode: "fragment", scope: "openid email profile",
      redirect_uri: window.location.origin + "/", state, nonce }).toString();
    window.location.assign(u.toString());
  };
  const joinExisting = async () => {
    if (!invite) return;
    try {
      const l = await api("/auth/login", { method: "POST", body: JSON.stringify({ email: invite.email, password: f.password, code: f.code || undefined }) });
      setToken(l.token);
      const r = await api("/auth/accept-invitation/signed-in", { method: "POST", body: JSON.stringify({ token: invite.token }) });
      window.history.replaceState(null, "", window.location.pathname); setToken(r.token); authed.current();
    } catch (e: any) {
      if (e.message === "mfa_required") { setNeedCode(true); setErr("Enter the 6-digit code from your authenticator app."); } else setErr(e.message);
    }
  };
  const acceptInvite = async () => {
    if (!invite) return;
    try {
      const r = await api("/auth/accept-invitation", { method: "POST", body: JSON.stringify({ token: invite.token, password: f.password }) });
      window.history.replaceState(null, "", window.location.pathname); setToken(r.token); onAuthed();
    } catch (e: any) { setErr(e.message); }
  };
  const submit = async () => {
    try {
      const r = mode === "register" ? await api("/tenants", { method: "POST", body: JSON.stringify({ organisation: f.organisation, email: f.email, password: f.password, business_description: f.about || undefined, accept_terms: f.accept }) })
                                    : await api("/auth/login", { method: "POST", body: JSON.stringify({ email: f.email, password: f.password, code: f.code || undefined }) });
      setToken(r.token); onAuthed();
    } catch (e: any) {
      if (e.message === "mfa_required") { setNeedCode(true); setErr("Enter the 6-digit code from your authenticator app (or a recovery code)."); }
      else setErr(e.message);
    }
  };
  if (invite) return (
    <div style={{ ...card, maxWidth: 380, margin: "80px auto" }} data-testid="accept-invite">
      <h2>Join {invite.organisation}</h2>
      {invite.existing_account ? <>
        <p>You are invited as <b>{invite.role}</b>. {invite.email} already has an account: sign in to add this workspace to it.</p>
        <input placeholder="Your password" type="password" autoComplete="current-password" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} />
        {needCode && <input placeholder="Authenticator or recovery code" autoComplete="one-time-code" value={f.code} onChange={e => setF({ ...f, code: e.target.value })} />}
        <p><button onClick={joinExisting} disabled={!f.password}>Sign in and join</button></p></> : <>
        <p>You are invited as <b>{invite.role}</b> ({invite.email}). Choose a password to finish.</p>
        <input placeholder="Password (10+ chars)" type="password" autoComplete="new-password" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} />
        <p><button onClick={acceptInvite} disabled={f.password.length < 10}>Join</button></p></>}
      {err && <p role="alert" style={{ color: "#b00020" }}>{err}</p>}
    </div>);
  return (
    <div style={{ ...card, maxWidth: 380, margin: "80px auto" }}>
      <h2>DataPilot AI</h2>
      {sso && <p><button onClick={startSso} data-testid="sso-button">Sign in with Microsoft</button><br /><small>For people an administrator has already added.</small></p>}
      {mode === "register" && <input placeholder="Organisation" value={f.organisation} onChange={e => setF({ ...f, organisation: e.target.value })} />}
      <input placeholder="Email" value={f.email} onChange={e => setF({ ...f, email: e.target.value })} />
      <input placeholder="Password (10+ chars)" type="password" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} />
      {mode === "register" && <input placeholder="What does your business do? (optional)" maxLength={500} value={f.about} onChange={e => setF({ ...f, about: e.target.value })} />}
      {mode === "register" && <label style={{ display: "block", fontSize: 13, margin: "6px 0" }}><input type="checkbox" checked={f.accept} onChange={e => setF({ ...f, accept: e.target.checked })} style={{ display: "inline", width: "auto", marginRight: 6 }} />I accept the terms and the privacy notice</label>}
      {mode === "login" && needCode && <input placeholder="Authenticator or recovery code" autoComplete="one-time-code" value={f.code} onChange={e => setF({ ...f, code: e.target.value })} />}
      <p><button onClick={submit}>{mode === "register" ? "Create workspace" : "Sign in"}</button>{" "}
        <a href="#" onClick={e => { e.preventDefault(); setMode(mode === "login" ? "register" : "login"); }}>{mode === "login" ? "Register" : "Sign in"}</a></p>
      {err && <p role="alert" style={{ color: "#b00020" }}>{err}</p>}
    </div>
  );
}

function ConsentBanner() {
  const [c, setC] = useState<any>(null);
  useEffect(() => { api("/consent").then(setC).catch(() => {}); }, []);
  if (!c || c.up_to_date) return null;
  return (<div style={{ ...card, border: "1px solid #b45309" }} role="status" data-testid="consent-banner">
    The terms and privacy notice were updated (version {c.current_version}).{" "}
    <button onClick={async () => { try { setC(await api("/consent", { method: "POST" }).then(() => api("/consent"))); } catch { /* shown again next time */ } }}>I accept</button>
  </div>);
}

function Home() {
  const [tiles, setTiles] = useState<any[]>([]);
  const [hot, setHot] = useState<any[]>([]);
  const [ins, setIns] = useState<any[]>([]);
  const [qw, setQw] = useState<any[]>([]);
  const [issues, setIssues] = useState<any[]>([]);
  useEffect(() => {
    api("/health").then(r => setIssues(r.issues)).catch(() => {});
    api("/usage").then(r => setQw(r.quota?.warnings || [])).catch(() => {});
    api("/insights").then(r => setIns(r.insights)).catch(() => {});
    api("/dashboard").then(r => setTiles(r.tiles)).catch(() => {});
    api("/alerts").then(r => setHot(r.filter((a: any) => a.last_state === "triggered"))).catch(() => {});
  }, []);
  const banner = hot.length > 0 && <div data-testid="alert-banner" role="alert" style={{ ...card, borderColor: "#b00020", background: "#fdecee" }}>
    <b style={{ color: "#b00020" }}>{hot.length === 1 ? "1 alert is triggered" : `${hot.length} alerts are triggered`}</b>
    {hot.map(a => <div key={a.id}>{a.name}: {a.metric} is {a.last_value} ({a.comparison} {a.threshold})</div>)}
    <small>Details and checks are under Alerts.</small></div>;
  const attention = issues.length > 0 && <div data-testid="health-banner" role="status" style={{ ...card, borderColor: issues.some(i => i.severity === "high") ? "#b00020" : "#8a5a00", background: "#fff6e5" }}>
    <b>{issues.length === 1 ? "1 item needs attention" : `${issues.length} items need attention`}</b>
    {issues.slice(0, 5).map(i => <div key={i.key}>{i.message}</div>)}
    <small>Source health is under Data Sources.</small></div>;
  const quota = qw.length > 0 && <div data-testid="quota-banner" role="status" style={{ ...card, borderColor: "#8a5a00", background: "#fff6e5" }}>
    <b style={{ color: "#8a5a00" }}>{qw.some(w => w.reached) ? "A plan limit has been reached" : "You are close to a plan limit"}</b>
    {qw.map(w => <div key={w.item}>{w.message}</div>)}
    <small>Limits are part of your plan. Ask your administrator to review the plan if you need more.</small></div>;
  const insights = ins.length > 0 && <div style={card} data-testid="insights">
    <h3 style={{ marginTop: 0 }}>Insights</h3>
    {ins.map(i => <div key={i.metric} style={{ marginBottom: 8 }}>
      <div>{i.headline}</div>
      {i.anomaly && <div style={{ color: "#8a5a00" }}>Unusual: {i.anomaly.month} is {Math.abs(i.anomaly.z_score)} standard deviations {i.anomaly.z_score > 0 ? "above" : "below"} its recent average.</div>}
    </div>)}
    <small>Computed from your approved metrics. It shows where numbers moved, not why; ask "Why did gross profit change?" under Ask Your Data for the breakdown by product, region and customer.</small></div>;
  if (!tiles.length) return <>{banner}{attention}{quota}<div style={card}>No approved metrics with data yet. Upload a file under Data Sources and the model is set up for you when the columns are clear.</div></>;
  return <>{banner}{attention}{quota}{insights}{tiles.map(t => (
    <div key={t.metric} style={card}>
      <h3 style={{ margin: 0 }}>{t.label}: {Number(t.total).toLocaleString()}</h3>
      {t.caveats.map((c: string) => <small key={c} style={{ color: "#8a5a00" }}>{c}</small>)}
      <Spark rows={t.trend} />
    </div>))}</>;
}

function Spark({ rows }: { rows: [string, number][] }) {
  if (rows.length < 2) return null;
  const vals = rows.map(r => Number(r[1])), max = Math.max(...vals), min = Math.min(...vals, 0);
  const pts = vals.map((v, i) => `${(i / (vals.length - 1)) * 300},${60 - ((v - min) / (max - min || 1)) * 55}`).join(" ");
  return <svg viewBox="0 0 300 64" preserveAspectRatio="none" style={{ width: "100%", maxWidth: 300, height: 64 }} role="img" aria-label="trend by month"><polyline fill="none" stroke="#2563eb" strokeWidth={2} vectorEffect="non-scaling-stroke" points={pts} /></svg>;
}

const FACT_FIELDS: [string, string][] = [
  ["order_id", "Order ID"], ["order_date", "Order date"], ["net_sales", "Net sales (revenue)"],
  ["cost_of_goods_sold", "Cost of goods sold"], ["product", "Product"], ["region", "Region"], ["customer", "Customer"],
];

function Bars({ rows }: { rows: any[][] }) {
  const vals = rows.map(r => Number(r[r.length - 1])), max = Math.max(...vals.map(Math.abs), 1);
  return <div>{rows.slice(0, 12).map((r, i) => <div key={i} style={{ display: "flex", alignItems: "center", gap: 6, margin: "3px 0", fontSize: 13 }}>
    <span style={{ width: 120, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{String(r[0])}</span>
    <span style={{ background: "#2563eb", height: 12, width: `${Math.max(2, Math.abs(vals[i]) / max * 150)}px`, display: "inline-block" }} aria-hidden />
    <span>{Number(vals[i]).toLocaleString()}</span></div>)}</div>;
}

function TileView({ t }: { t: any }) {
  const box = { ...card, marginBottom: 0 } as const;
  if (t.status !== "ok") return <div style={{ ...box, background: "#fff6e5" }} data-tile={t.title}><b>{t.title}</b><p style={{ margin: "6px 0 0", color: "#8a5a00" }}>{t.message}</p></div>;
  if (t.visualization === "number+trend") return (<div style={box} data-tile={t.title}>
    <div style={{ color: "#555" }}>{t.title}</div>
    <div style={{ fontSize: 26, fontWeight: 600 }}>{t.total == null ? "-" : Number(t.total).toLocaleString()}</div>
    <Spark rows={t.trend} />
    {t.freshness?.latest_order_date && <small>data up to {t.freshness.latest_order_date}</small>}
    {t.caveats.map((c: string) => <div key={c}><small style={{ color: "#8a5a00" }}>{c}</small></div>)}</div>);
  if (t.visualization === "text") return (<div style={box} data-tile={t.title}><b>{t.title}</b><p>{t.headline}</p>{t.caveats.map((c: string) => <div key={c}><small>{c}</small></div>)}</div>);
  const numeric = t.rows.length > 0 && t.rows[0].length >= 2 && !isNaN(Number(t.rows[0][t.rows[0].length - 1]));
  return (<div style={box} data-tile={t.title}><b>{t.title}</b>
    {t.visualization === "number" && t.rows.length === 1 && <div style={{ fontSize: 26, fontWeight: 600 }}>{Number(t.rows[0][0]).toLocaleString()}</div>}
    {t.visualization === "bar_chart" && numeric && <Bars rows={t.rows} />}
    {t.visualization === "line_chart" && numeric && <Spark rows={t.rows.map((r: any[]) => [String(r[0]), Number(r[r.length - 1])])} />}
    {(t.visualization === "table" || !numeric) && t.visualization !== "number" && <table><thead><tr>{t.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{t.rows.slice(0, 20).map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j}>{String(v)}</td>)}</tr>)}</tbody></table>}
    <div><small>{t.metric.label} v{t.metric.version}{t.freshness?.latest_order_date ? ` - data up to ${t.freshness.latest_order_date}` : ""}</small></div></div>);
}

function Dashboards() {
  const [list, setList] = useState<any[]>([]);
  const [view, setView] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [building, setBuilding] = useState(false);
  const [title, setTitle] = useState("");
  const [metrics, setMetrics] = useState<any[]>([]);
  const [reports, setReports] = useState<any[]>([]);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const show = useCallback(async (id: string) => { try { setView(await api(`/dashboards/${id}`)); } catch (e: any) { setMsg(e.message); } }, []);
  const load = useCallback(async (select?: string) => {
    const l = await api("/dashboards"); setList(l);
    const id = select || (l[0] && l[0].id);
    if (id) await show(id); else setView(null);
  }, [show]);
  useEffect(() => { load().catch(e => setMsg(e.message)); }, [load]);
  const auto = async () => { try { const d = await api("/dashboards/auto", { method: "POST" }); setMsg(""); await load(d.id); } catch (e: any) { setMsg(e.message); } };
  const startBuild = async () => {
    setBuilding(true); setTitle(""); setPick({});
    setMetrics((await api("/metrics")).filter((x: any) => x.status === "approved")); setReports(await api("/reports"));
  };
  const create = async () => {
    const tiles = [...metrics.filter(x => pick[`m:${x.name}`]).map(x => ({ kind: "metric", metric: x.name })),
                   ...reports.filter(x => pick[`r:${x.id}`]).map(x => ({ kind: "report", report_id: x.id }))];
    try { const d = await api("/dashboards", { method: "POST", body: JSON.stringify({ title, tiles }) }); setBuilding(false); setMsg(""); await load(d.id); }
    catch (e: any) { setMsg(e.message); }
  };
  const [editing, setEditing] = useState(false);
  const relayout = async (tiles: any[]) => {
    try { await api(`/dashboards/${view.id}`, { method: "PUT", body: JSON.stringify({ title: view.title, tiles }) }); setMsg(""); await show(view.id); }
    catch (e: any) { setMsg(e.message); }
  };
  const move = (i: number, d: number) => { const t = [...view.tiles]; const j = i + d; if (j < 0 || j >= t.length) return; [t[i], t[j]] = [t[j], t[i]]; relayout(t); };
  const drop = (i: number) => { if (view.tiles.length > 1) relayout(view.tiles.filter((_: any, j: number) => j !== i)); };
  const del = async (id: string) => { try { await api(`/dashboards/${id}`, { method: "DELETE" }); setMsg(""); await load(); } catch (e: any) { setMsg(e.message); } };
  return (<>
    <div style={card}>
      <p style={{ marginTop: 0 }}>A dashboard is a set of tiles. Each tile is recalculated from your approved metrics every time you open it.</p>
      <button onClick={auto}>Create overview from approved metrics</button>{" "}
      <button onClick={startBuild} style={{ background: "#6b7280" }}>New dashboard</button>
      {msg && <p role="alert" style={{ marginBottom: 0 }}>{msg}</p>}
      {list.length > 0 && <p style={{ marginBottom: 0 }}>{list.map(d => <button key={d.id} onClick={() => show(d.id)} disabled={view?.id === d.id} style={{ marginRight: 6 }}>{d.title}</button>)}</p>}
    </div>
    {building && <div style={card} data-testid="dashboard-builder">
      <label>Title<input value={title} onChange={e => setTitle(e.target.value)} /></label>
      <p style={{ marginBottom: 4 }}><b>Metrics</b></p>
      {metrics.map(x => <label key={x.name} style={{ display: "block" }}><input type="checkbox" style={{ display: "inline", width: "auto", marginRight: 6 }} checked={!!pick[`m:${x.name}`]} onChange={e => setPick(v => ({ ...v, [`m:${x.name}`]: e.target.checked }))} />{x.label}</label>)}
      <p style={{ marginBottom: 4 }}><b>Saved reports</b></p>
      {reports.length === 0 && <small>No saved reports yet. Save one from Ask Your Data.</small>}
      {reports.map(x => <label key={x.id} style={{ display: "block" }}><input type="checkbox" style={{ display: "inline", width: "auto", marginRight: 6 }} checked={!!pick[`r:${x.id}`]} onChange={e => setPick(v => ({ ...v, [`r:${x.id}`]: e.target.checked }))} />{x.title}</label>)}
      <p><button onClick={create} disabled={!title.trim() || !Object.values(pick).some(Boolean)}>Create dashboard</button> <button onClick={() => setBuilding(false)} style={{ background: "#6b7280" }}>Cancel</button></p>
    </div>}
    {view && <div data-testid="dashboard-view">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}><h3 style={{ margin: 0 }}>{view.title}</h3>
        <span><button onClick={() => setEditing(!editing)} style={{ background: "#6b7280" }}>{editing ? "Done" : "Arrange tiles"}</button>{" "}
        <button onClick={() => del(view.id)} style={{ background: "#6b7280" }}>Delete dashboard</button></span></div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 16 }}>{view.rendered.map((t: any, i: number) => (<div key={i}>
        {editing && <div style={{ marginBottom: 4 }}><button aria-label="Move tile earlier" onClick={() => move(i, -1)} disabled={i === 0}>←</button>{" "}
          <button aria-label="Move tile later" onClick={() => move(i, 1)} disabled={i === view.rendered.length - 1}>→</button>{" "}
          <button aria-label="Remove tile" onClick={() => drop(i)} disabled={view.rendered.length < 2} style={{ background: "#6b7280" }}>Remove</button></div>}
        <TileView t={t} /></div>))}</div>
    </div>}
    {!view && !building && <div style={card}>No dashboards yet. Create an overview to see your approved metrics at a glance.</div>}
  </>);
}


const STATE_LABEL: Record<string, [string, string]> = {
  ok: ["Up to date", "#1a7f37"], failed: ["Failed", "#b00020"], late: ["Late", "#8a5a00"],
  processing: ["Processing", "#2563eb"], empty: ["No files", "#6b7280"],
};

/** Data-source health: latest upload state, and how often a new file is expected (so a missing file is noticed). */
function SourceHealth({ canDelete = false, onDeleted = () => {} }: { canDelete?: boolean; onDeleted?: () => void }) {
  const [rows, setRows] = useState<any[]>([]);
  const [confirm, setConfirm] = useState("");
  const [days, setDays] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const load = useCallback(() => api("/health").then(r => {
    setRows(r.sources); setDays(Object.fromEntries(r.sources.map((x: any) => [x.id, x.expected_every_days ? String(x.expected_every_days) : ""])));
  }).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  const save = async (id: string) => {
    try { await api(`/data-sources/${id}`, { method: "PATCH", body: JSON.stringify({ expected_every_days: days[id] ? Number(days[id]) : 0 }) }); setMsg("Saved."); await load(); }
    catch (e: any) { setMsg(e.message); }
  };
  const remove = async (id: string, name: string) => {
    try { const r = await api(`/data-sources/${id}`, { method: "DELETE" }); setConfirm("");
      setMsg(`Deleted ${name}: ${r.files} file(s) and ${r.sales_rows_removed} sales row(s) removed.`); await load(); onDeleted(); }
    catch (e: any) { setConfirm(""); setMsg(e.message); }
  };
  if (!rows.length) return msg ? <div style={card}><small role="status">{msg}</small></div> : null;
  return (<div style={card} data-testid="source-health">
    <h3 style={{ marginTop: 0 }}>Source health</h3>
    <table><thead><tr><th>Source</th><th>State</th><th>Last upload</th><th>Expect a new file every</th>{canDelete && <th></th>}</tr></thead>
      <tbody>{rows.map(r => { const [label, colour] = STATE_LABEL[r.state] || [r.state, "#444"]; return (
        <tr key={r.id} data-source={r.name}>
          <td>{r.name}</td>
          <td><b style={{ color: colour }}>{label}</b><br /><small>{r.message}</small></td>
          <td>{r.last_upload_at ? new Date(r.last_upload_at).toLocaleString() : "-"}</td>
          <td><input type="number" min={0} max={365} placeholder="days" aria-label={`Days between files for ${r.name}`} style={{ width: 70, display: "inline" }}
            value={days[r.id] ?? ""} onChange={e => setDays(d => ({ ...d, [r.id]: e.target.value }))} /> days <button onClick={() => save(r.id)}>Save</button></td>
          {canDelete && <td>{confirm === r.id
            ? <><small style={{ display: "block", maxWidth: 260 }}>Deletes this source, its uploaded files and the tables built from them. Cannot be undone.</small>
                <button onClick={() => remove(r.id, r.name)} style={{ background: "#b00020" }}>Confirm delete</button> <button onClick={() => setConfirm("")}>Cancel</button></>
            : <button aria-label={`Delete ${r.name}`} onClick={() => setConfirm(r.id)} style={{ background: "#6b7280" }}>Delete</button>}</td>}
        </tr>); })}</tbody></table>
    {msg && <small role="status">{msg}</small>}
    <small style={{ display: "block", marginTop: 6 }}>If nothing arrives within that time the source is shown as Late. Leave blank to switch the check off.</small>
  </div>);
}

/** Management summary: generated weekly by the worker and on request. */
function Forecast() {
  const [metrics, setMetrics] = useState<any[]>([]);
  const [metric, setMetric] = useState("");
  const [months, setMonths] = useState("3");
  const [method, setMethod] = useState("auto");
  const [out, setOut] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api("/metrics").then(r => { const ok = r.filter((x: any) => x.status === "approved"); setMetrics(ok); if (ok[0]) setMetric(ok[0].name); }).catch(() => {}); }, []);
  const run = async () => { setErr(""); setOut(null); try { setOut(await api(`/forecast?metric=${encodeURIComponent(metric)}&months=${months}&method=${method}`)); } catch (e: any) { setErr(e.message); } };
  return (<div style={card} data-testid="forecast">
    <h3 style={{ marginTop: 0 }}>Where the next months are heading</h3>
    <small>A simple projection with a range: a straight line through recent months, or (with 24+ months) the same months last year adjusted for growth. Not a promise.</small>
    <p><select aria-label="Forecast metric" value={metric} onChange={e => setMetric(e.target.value)}>{metrics.map(x => <option key={x.name} value={x.name}>{x.label}</option>)}</select>{" "}
      <select aria-label="Months ahead" value={months} onChange={e => setMonths(e.target.value)}>{[1, 2, 3, 4, 5, 6].map(n => <option key={n} value={n}>{n} month{n > 1 ? "s" : ""}</option>)}</select>{" "}
      <select aria-label="Method" value={method} onChange={e => setMethod(e.target.value)}><option value="auto">Best available</option><option value="linear">Straight line</option><option value="seasonal">Seasonal (24+ months)</option></select>{" "}
      <button onClick={run} disabled={!metric}>Project</button></p>
    {err && <p role="alert">{err}</p>}
    {out && <><table><thead><tr><th>Month</th><th>Expected</th><th>Likely range</th></tr></thead><tbody>
      {out.forecast.map((f: any) => <tr key={f.month}><td>{f.month}</td><td>{f.expected.toLocaleString()}</td><td>{f.low.toLocaleString()} to {f.high.toLocaleString()}</td></tr>)}</tbody></table>
      <ul>{out.caveats.map((c: string) => <li key={c}><small>{c}</small></li>)}</ul></>}
  </div>);
}

function Notifications() {
  const [n, setN] = useState<any>(null);
  const [hook, setHook] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => { api("/notifications").then(setN).catch(() => {}); }, []);
  if (!n) return null;
  const set = async (k: string, v: boolean) => { try { setN(await api("/notifications", { method: "PUT", body: JSON.stringify({ [k]: v }) })); setMsg(""); } catch (e: any) { setMsg(e.message); } };
  return (<div style={card} data-testid="notifications">
    <h3 style={{ marginTop: 0 }}>E-mail notifications</h3>
    <small>Sent by e-mail to the {n.recipients} administrator{n.recipients === 1 ? "" : "s"} of this workspace{n.webhook ? " and to your chat channel" : ""}.{!n.mail_configured && !n.webhook && " No mail server or chat webhook is set up yet, so nothing is sent (see the set-up guide)."}</small>
    <p><label><input type="checkbox" checked={n.alerts} onChange={e => set("alerts", e.target.checked)} style={{ display: "inline", width: "auto" }} /> When an alert triggers or recovers</label></p>
    <p><label><input type="checkbox" checked={n.weekly_summary} onChange={e => set("weekly_summary", e.target.checked)} style={{ display: "inline", width: "auto" }} /> The weekly summary</label></p>
    <p><input aria-label="Chat webhook address" type="password" autoComplete="off" placeholder={n.webhook ? `Chat webhook set (${n.webhook}); paste a new address to replace` : "Teams or Slack incoming-webhook address (optional)"} value={hook} onChange={e => setHook(e.target.value)} />
      <button disabled={!hook.trim()} onClick={async () => { try { setN(await api("/notifications/webhook", { method: "PUT", body: JSON.stringify({ url: hook.trim() }) })); setHook(""); setMsg("Chat webhook saved."); } catch (e: any) { setMsg(e.message); } }}>Save webhook</button>{" "}
      {n.webhook && <button style={{ background: "#6b7280" }} onClick={async () => { try { setN(await api("/notifications/webhook", { method: "PUT", body: JSON.stringify({ url: null }) })); setMsg("Chat webhook removed."); } catch (e: any) { setMsg(e.message); } }}>Remove</button>}{" "}
      <button style={{ background: "#6b7280" }} onClick={async () => { try { const r = await api("/notifications/test", { method: "POST" }); setMsg(`Test sent: ${r.emails} e-mail(s)${r.webhook ? ", chat message" : ""}.`); } catch (e: any) { setMsg(e.message); } }}>Send a test</button></p>
    {msg && <p role="alert">{msg}</p>}
  </div>);
}

function Recommendations() {
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [canAct, setCanAct] = useState(false);
  const load = useCallback(() => api(`/recommendations${showAll ? "?include_dismissed=true" : ""}`).then(setData).catch(e => setErr(e.message)), [showAll]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { api("/auth/me").then(r => setCanAct(r.role === "admin" || r.role === "analyst")).catch(() => {}); }, []);
  const mark = async (id: string, status: string) => { try { await api(`/recommendations/${encodeURIComponent(id).replace(/%3A/g, ":")}/status`, { method: "PUT", body: JSON.stringify({ status }) }); await load(); } catch (e: any) { setErr(e.message); } };
  if (err) return <div style={card} role="alert">{err}</div>;
  if (!data) return null;
  const colour: Record<string, string> = { high: "#166534", medium: "#8a5a00", low: "#991b1b" };
  return (<div style={card} data-testid="recommendations">
    <h3 style={{ marginTop: 0 }}>Recommendations</h3>
    <small>{data.note}</small>
    {data.tracking && (data.tracking.acted > 0 || data.tracking.dismissed > 0) && <p><small>Acted on: {data.tracking.acted} · Dismissed: {data.tracking.dismissed} · Open: {data.tracking.open}{" "}
      <a href="#" onClick={e => { e.preventDefault(); setShowAll(!showAll); }}>{showAll ? "hide dismissed" : "show dismissed"}</a></small></p>}
    {data.recommendations.length === 0 && <p>Nothing to recommend yet. This needs approved metrics and at least two complete months of data.</p>}
    {data.recommendations.map((r: any) => (<div key={r.id} style={{ borderTop: "1px solid #e5e7eb", marginTop: 12, paddingTop: 8 }} data-rec={r.id}>
      <b>{r.title}</b> <small style={{ color: colour[r.confidence.level] }}>confidence: {r.confidence.level}</small>
      {r.action?.status !== "open" && <small> · <b>{r.action.status === "acted" ? "Acted on" : "Dismissed"}</b>{r.action.note ? `: ${r.action.note}` : ""}</small>}
      <ul style={{ margin: "6px 0" }}>{r.evidence.map((e: string) => <li key={e}>{e}</li>)}</ul>
      {r.impact && <p style={{ margin: "4px 0" }}><small><b>In money:</b> {r.impact.per_month.toLocaleString(undefined, { maximumFractionDigits: 0 })} {r.impact.currency} a month; {r.impact.over_12_months_if_unchanged.toLocaleString(undefined, { maximumFractionDigits: 0 })} over 12 months if it simply continued. <i>{r.impact.basis}</i></small></p>}
      <div><small><b>What to check:</b></small><ul style={{ margin: "2px 0" }}>{r.next_steps.map((e: string) => <li key={e}>{e}</li>)}</ul></div>
      <details><summary>Why this confidence, and caveats</summary>
        <ul>{r.confidence.reasons.map((e: string) => <li key={e}>{e}</li>)}</ul>
        <ul>{r.caveats.map((e: string) => <li key={e}>{e}</li>)}</ul></details>
      {canAct && r.kind !== "data_problem" && <p style={{ margin: "6px 0 0" }}>
        {r.action?.status !== "acted" && <button onClick={() => mark(r.id, "acted")}>I acted on this</button>}{" "}
        {r.action?.status !== "dismissed" && <button onClick={() => mark(r.id, "dismissed")} style={{ background: "#6b7280" }}>Dismiss</button>}{" "}
        {r.action?.status !== "open" && <button onClick={() => mark(r.id, "open")} style={{ background: "#6b7280" }}>Reopen</button>}</p>}
    </div>))}
  </div>);
}

function Summaries() {
  const [list, setList] = useState<any[]>([]);
  const [open, setOpen] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const load = useCallback(async () => {
    const l = await api("/summaries"); setList(l);
    if (l.length) setOpen(await api(`/summaries/${l[0].id}`));
  }, []);
  useEffect(() => { load().catch(() => {}); }, [load]);
  const gen = async () => { try { setMsg("Generating…"); const r = await api("/summaries/generate", { method: "POST" }); setOpen(r); setMsg(""); setList(await api("/summaries")); } catch (e: any) { setMsg(e.message); } };
  const c = open?.content;
  return (<div style={card} data-testid="summary">
    <h3 style={{ marginTop: 0 }}>Management summary</h3>
    <p style={{ marginTop: 0 }}>A short summary is created every week. You can also create one now for the last 7 days. <button onClick={gen}>Create summary now</button> {msg && <span role="status">{msg}</span>}</p>
    {!c ? <p>No summary yet.</p> : <>
      <p style={{ fontWeight: 600 }} data-testid="summary-headline">{c.headline}</p>
      <small>{c.period.start} to {c.period.end} ({open.kind === "weekly" ? "weekly" : "on request"})</small>
      {c.metrics.length > 0 && <ul>{c.metrics.map((x: any) => <li key={x.label}>{x.headline}</li>)}</ul>}
      <p style={{ marginBottom: 4 }}><b>This period</b></p>
      <ul style={{ marginTop: 0 }}>
        <li>{c.operations.files_uploaded} file(s) uploaded, {c.operations.rows_loaded} rows loaded{c.operations.uploads_failed ? `, ${c.operations.uploads_failed} failed` : ""}</li>
        <li>{c.operations.questions_answered} question(s) answered, {c.operations.questions_refused} refused</li>
        <li>{c.operations.alerts_triggered} alert(s) triggered, {c.operations.alerts_recovered} recovered</li>
      </ul>
      {c.attention.length > 0 && <><p style={{ marginBottom: 4 }}><b>Needs attention</b></p><ul style={{ marginTop: 0 }}>{c.attention.map((a: any) => <li key={a.key}>{a.message}</li>)}</ul></>}
      {c.caveats.map((x: string) => <div key={x}><small style={{ color: "#8a5a00" }}>{x}</small></div>)}
      <small style={{ display: "block", marginTop: 6 }}>{c.note}</small></>}
  </div>);
}

/** Web address connector: fetch a public https file now or on a schedule. */
function WebConnections({ onChange }: { onChange: () => void }) {
  const [rows, setRows] = useState<any[]>([]);
  const [name, setName] = useState(""); const [url, setUrl] = useState(""); const [hours, setHours] = useState("24");
  const [pg, setPg] = useState({ type: "none", records_field: "", next_field: "next", param: "", cursor_field: "next_cursor" });
  const [cred, setCred] = useState({ kind: "none", token: "", username: "", password: "", header: "", value: "" });
  const [msg, setMsg] = useState("");
  const load = useCallback(() => api("/health").then(r => setRows(r.sources.filter((x: any) => x.connected))).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  const say = (e: any) => setMsg(e.message || String(e));
  const fetchNow = async (id: string) => {
    try { const r = await api(`/data-sources/${id}/sync`, { method: "POST" });
      setMsg(r.status === "unchanged" ? "Fetched: the file has not changed since last time." : "Fetched. It is being processed like an upload."); }
    catch (e) { say(e); }
    await load(); onChange();
  };
  const connect = async () => {
    try {
      const src = await api("/data-sources", { method: "POST", body: JSON.stringify({ name }) });
      try { await api(`/data-sources/${src.id}/connection`, { method: "PUT", body: JSON.stringify({ url, sync_every_hours: hours ? Number(hours) : null, ...(cred.kind !== "none" ? { credential: cred } : {}), ...(pg.type !== "none" ? { pagination: { type: pg.type, records_field: pg.records_field, ...(pg.type === "next_url" ? { next_field: pg.next_field } : {}), ...(pg.type !== "next_url" && pg.param ? { param: pg.param } : {}), ...(pg.type === "cursor" ? { cursor_field: pg.cursor_field } : {}) } } : {}) }) }); }
      catch (e) { await api(`/data-sources/${src.id}/connection`, { method: "DELETE" }).catch(() => {}); throw e; }
      setName(""); setUrl(""); setCred({ kind: "none", token: "", username: "", password: "", header: "", value: "" }); setMsg("Connected."); await fetchNow(src.id);
    } catch (e) { say(e); }
  };
  const disconnect = async (id: string) => { try { await api(`/data-sources/${id}/connection`, { method: "DELETE" }); setMsg("Disconnected."); await load(); onChange(); } catch (e) { say(e); } };
  return (<div style={card} data-testid="web-connections">
    <h3 style={{ marginTop: 0 }}>Fetch from a web address</h3>
    <small>Public https addresses only (a pre-signed link is fine). Addresses on private networks are refused. Do not put a password in the address: use the sign-in option below, which is stored encrypted, never shown again, and sent only to that address.</small>
    <p style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
      <input placeholder="Name" aria-label="Web source name" value={name} onChange={e => setName(e.target.value)} style={{ width: 160 }} />
      <input placeholder="https://example.com/sales.csv" aria-label="Web address" value={url} onChange={e => setUrl(e.target.value)} style={{ width: 340 }} />
      <select aria-label="How often to fetch" value={hours} onChange={e => setHours(e.target.value)}>
        <option value="">Only when I press Fetch now</option><option value="1">Every hour</option><option value="6">Every 6 hours</option>
        <option value="24">Every day</option><option value="168">Every week</option></select>
      <select aria-label="Sign-in kind" value={cred.kind} onChange={e => setCred({ ...cred, kind: e.target.value })}>
        <option value="none">No sign-in needed</option><option value="bearer">Bearer token</option><option value="basic">User name and password</option><option value="header">Custom header (API key)</option></select>
      {cred.kind === "bearer" && <input type="password" autoComplete="off" placeholder="Token" aria-label="Token" value={cred.token} onChange={e => setCred({ ...cred, token: e.target.value })} />}
      {cred.kind === "basic" && <><input placeholder="User name" aria-label="User name" autoComplete="off" value={cred.username} onChange={e => setCred({ ...cred, username: e.target.value })} style={{ width: 140 }} />
        <input type="password" autoComplete="new-password" placeholder="Password" aria-label="Password" value={cred.password} onChange={e => setCred({ ...cred, password: e.target.value })} style={{ width: 140 }} /></>}
      {cred.kind === "header" && <><input placeholder="Header name, e.g. X-Api-Key" aria-label="Header name" value={cred.header} onChange={e => setCred({ ...cred, header: e.target.value })} style={{ width: 180 }} />
        <input type="password" autoComplete="off" placeholder="Value" aria-label="Header value" value={cred.value} onChange={e => setCred({ ...cred, value: e.target.value })} style={{ width: 160 }} /></>}
      <select aria-label="Paged API" value={pg.type} onChange={e => setPg({ ...pg, type: e.target.value })}>
        <option value="none">A single file</option><option value="next_url">Paged API: link to next page</option><option value="page">Paged API: page numbers</option><option value="cursor">Paged API: cursor</option></select>
      {pg.type !== "none" && <input aria-label="Records field" placeholder="Where the records are, e.g. data.items (blank = whole answer)" value={pg.records_field} onChange={e => setPg({ ...pg, records_field: e.target.value })} style={{ width: 300 }} />}
      {pg.type === "next_url" && <input aria-label="Next field" placeholder="next" value={pg.next_field} onChange={e => setPg({ ...pg, next_field: e.target.value })} style={{ width: 110 }} />}
      {pg.type === "cursor" && <><input aria-label="Cursor field" placeholder="next_cursor" value={pg.cursor_field} onChange={e => setPg({ ...pg, cursor_field: e.target.value })} style={{ width: 130 }} />
        <input aria-label="Cursor parameter" placeholder="cursor" value={pg.param} onChange={e => setPg({ ...pg, param: e.target.value })} style={{ width: 110 }} /></>}
      <button onClick={connect} disabled={!name.trim() || !url.trim()}>Connect and fetch</button></p>
    {msg && <p role="status" data-testid="web-msg">{msg}</p>}
    {rows.length > 0 && <table><thead><tr><th>Source</th><th>State</th><th>Schedule</th><th /></tr></thead><tbody>{rows.map(r => (
      <tr key={r.id} data-source={r.name}><td>{r.name}</td><td>{r.message}</td><td>{r.sync_every_hours ? `every ${r.sync_every_hours} h` : "manual"}</td>
        <td><button onClick={() => fetchNow(r.id)}>Fetch now</button> <button onClick={() => disconnect(r.id)} style={{ background: "#6b7280" }}>Disconnect</button></td></tr>))}</tbody></table>}
  </div>);
}

function DatabaseConnection({ onChange }: { onChange: () => void }) {
  const blank = { name: "", host: "", port: "5432", database: "", username: "", password: "", query: "", hours: "24" };
  const [f, setF] = useState(blank);
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState(false);
  const connect = async () => {
    let id = "";
    try {
      id = (await api("/data-sources", { method: "POST", body: JSON.stringify({ name: f.name }) })).id;
      await api(`/data-sources/${id}/database`, { method: "PUT", body: JSON.stringify({ host: f.host, port: Number(f.port), database: f.database, username: f.username, password: f.password, query: f.query, sync_every_hours: f.hours ? Number(f.hours) : null }) });
      setF(blank); setOpen(false); setMsg("Connected. Reading from the database now…");
      const r = await api(`/data-sources/${id}/sync`, { method: "POST" });
      setMsg(r.status === "unchanged" ? "Read: nothing has changed since last time." : "Read. It is being processed like an upload.");
    } catch (e: any) { if (id && !msg.startsWith("Connected")) await api(`/data-sources/${id}`, { method: "DELETE" }).catch(() => {}); setMsg(e.message); }
    onChange();
  };
  return (<div style={card} data-testid="database-connection">
    <h3 style={{ marginTop: 0 }}>Read from a PostgreSQL database</h3>
    <small>Create a read-only database user for DataPilot AI and allow connections to the server from the internet. The password is stored encrypted and never shown again; the session is read-only and each query is limited to 30 seconds and the upload size limit. Manage or disconnect it in the list above.</small>
    {!open ? <p><button onClick={() => setOpen(true)}>Connect a database</button></p> : <div style={{ display: "grid", gap: 6, maxWidth: 520, marginTop: 8 }}>
      <input aria-label="Database source name" placeholder="Name" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} />
      <span style={{ display: "flex", gap: 6 }}><input aria-label="Server address" placeholder="Server, e.g. db.example.com" value={f.host} onChange={e => setF({ ...f, host: e.target.value })} style={{ flex: 1 }} />
        <input aria-label="Port" value={f.port} onChange={e => setF({ ...f, port: e.target.value })} style={{ width: 80 }} /></span>
      <input aria-label="Database name" placeholder="Database" value={f.database} onChange={e => setF({ ...f, database: e.target.value })} />
      <span style={{ display: "flex", gap: 6 }}><input aria-label="Database user" placeholder="Read-only user" autoComplete="off" value={f.username} onChange={e => setF({ ...f, username: e.target.value })} />
        <input aria-label="Database password" type="password" placeholder="Password" autoComplete="new-password" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} /></span>
      <textarea aria-label="Table or query" rows={3} placeholder="A table (public.orders) or one SELECT query" value={f.query} onChange={e => setF({ ...f, query: e.target.value })} />
      <select aria-label="Database refresh" value={f.hours} onChange={e => setF({ ...f, hours: e.target.value })}><option value="">Only when I press Fetch now</option><option value="6">Every 6 hours</option><option value="24">Every day</option><option value="168">Every week</option></select>
      <span><button onClick={connect} disabled={!f.name.trim() || !f.host.trim() || !f.database.trim() || !f.username || !f.password || !f.query.trim()}>Connect and read</button>{" "}<button onClick={() => setOpen(false)} style={{ background: "#6b7280" }}>Cancel</button></span></div>}
    {msg && <p role="status">{msg}</p>}
  </div>);
}

function Sources() {
  const [msg, setMsg] = useState("");
  const [note, setNote] = useState("");   // result of the last approve, shown next to the button
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [results, setResults] = useState<{ name: string; status: string }[]>([]);
  const [reload, setReload] = useState(0);
  const [isWriter, setIsWriter] = useState(false);
  useEffect(() => { api("/auth/me").then(r => setIsWriter(r.role === "admin" || r.role === "analyst")).catch(() => {}); }, []);
  const [datasets, setDatasets] = useState<any[]>([]);
  const [profile, setProfile] = useState<any>(null);
  const [quality, setQuality] = useState<any>(null);
  const [versions, setVersions] = useState<any[]>([]);
  const [rels, setRels] = useState<any[]>([]);
  const refresh = useCallback(() => api("/datasets").then(setDatasets), []);
  useEffect(() => { refresh().catch(() => {}); }, [refresh]);

  // One file: upload, then wait for the worker. Returns a short result for the list below the picker.
  const uploadOne = async (file: File): Promise<string> => {
    try {
      const src = await api("/data-sources", { method: "POST", body: JSON.stringify({ name: file.name }) });
      const fd = new FormData(); fd.append("file", file);
      const up = await api(`/data-sources/${src.id}/uploads`, { method: "POST", body: fd });
      for (let i = 0; i < 60; i++) {
        const j = await api(`/jobs/${up.job_id}`);
        if (j.status === "succeeded") {
          const d = (j.datasets || [])[0];
          if (d?.auto === "built") return "ingested and set up automatically";
          if (d?.auto === "needs_review") return "ingested - needs your check (open it below)";
          return "ingested";
        }
        if (j.status === "failed") return `failed: ${j.error_message}`;
        await new Promise(r => setTimeout(r, 1000));
      }
      return "still processing - check back shortly";
    } catch (e: any) { return `failed: ${e.message}`; }
  };
  // Several files: one after another (keeps within the upload rate limit); a failure does not stop the rest.
  const uploadMany = async (files: File[]) => {
    setMsg(""); setResults(files.map(f => ({ name: f.name, status: "waiting" })));
    for (let i = 0; i < files.length; i++) {
      setResults(r => r.map((x, k) => k === i ? { ...x, status: "uploading…" } : x));
      const status = await uploadOne(files[i]);
      setResults(r => r.map((x, k) => k === i ? { ...x, status } : x));
      refresh().catch(() => {});
    }
    setMsg(`${files.length} file${files.length === 1 ? "" : "s"} processed.`);
  };
  const open = async (id: string) => {
    const pr = await api(`/datasets/${id}/profile`);
    // An approved dataset shows the columns that were actually saved; otherwise the automatic suggestions.
    setMapping(pr.model_status === "approved" && pr.column_mapping && Object.keys(pr.column_mapping).length
      ? pr.column_mapping
      : Object.fromEntries(Object.entries<any>(pr.profile.suggested_mapping || {})
        .filter(([, v]) => !v.needs_clarification).map(([k, v]) => [k, v.column])));
    setNote("");
    setProfile(pr);
    setQuality(await api(`/datasets/${id}/quality`).catch(() => null));
    setVersions((await api(`/datasets/${id}/schema-versions`).catch(() => ({ versions: [] }))).versions);
    setRels((await api("/relationships").catch(() => ({ relationships: [] }))).relationships);
  };
  const approve = async () => {
    const chosen = Object.fromEntries(Object.entries(mapping).filter(([, v]) => v));
    try { const r = await api(`/datasets/${profile.id}/approve`, { method: "POST", body: JSON.stringify({ mapping: chosen }) });
      const text = `Saved. Model built: ${r.rows_loaded} rows loaded, ${r.rows_rejected} quarantined.`;
      setMsg(text); refresh(); await open(profile.id); setNote(text); }
    catch (e: any) { setMsg(e.message); setNote(`Not saved: ${e.message}`); }
  };
  const approveDim = async () => {
    const sd = profile.profile.suggested_dimension;
    try { const r = await api(`/datasets/${profile.id}/approve`, { method: "POST", body: JSON.stringify({ mapping: sd.mapping, role: sd.role }) });
      const text = `Saved. ${sd.label} list built: ${r.rows_loaded} loaded, ${r.rows_rejected} quarantined.`;
      setMsg(text); refresh(); await open(profile.id); setNote(text); }
    catch (e: any) { setMsg(e.message); setNote(`Not saved: ${e.message}`); }
  };
  return (<>
    <SourceHealth key={results.map(r => r.status).join("|") + reload} canDelete={isWriter} onDeleted={() => { refresh().catch(() => {}); }} />
    {isWriter && <WebConnections onChange={() => { setReload(x => x + 1); refresh().catch(() => {}); }} />}
    {isWriter && <DatabaseConnection onChange={() => { setReload(x => x + 1); refresh().catch(() => {}); }} />}
    <div style={card}>
      <input type="file" multiple accept=".csv,.xlsx,.txt,.json,.jsonl,.xml" aria-label="Choose files to upload"
        onChange={e => { const fs = Array.from(e.target.files || []); e.target.value = ""; if (fs.length) uploadMany(fs); }} /> <span>{msg}</span>
      {results.length > 0 && <ul data-testid="upload-results" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
        {results.map((r, i) => <li key={i}>{r.name} - {r.status}</li>)}</ul>}
    </div>
    <div style={card}>{datasets.map(d => <div key={d.id}><a href="#" onClick={e => { e.preventDefault(); open(d.id); }}>{d.name}</a> — {d.rows} rows — {d.model_status}{d.role && d.role !== "fact_sales" ? ` (${d.role === "dim_product" ? "products" : "customers"} list)` : ""}</div>)}</div>
    {profile && <div style={card}>
      <h3>{profile.name}</h3>
      <table><thead><tr><th>Column</th><th>Type</th><th>Nulls</th><th>Distinct</th></tr></thead>
        <tbody>{profile.profile.columns.map((c: any) => <tr key={c.name}><td>{c.name}</td><td>{c.type}</td><td>{c.null_count}</td><td>{c.distinct}</td></tr>)}</tbody></table>
      {profile.profile.auto?.status === "built" && <p data-testid="auto-note" style={{ background: "#eef7ee", padding: 8, borderRadius: 6 }}>
        Detected and set up automatically ({profile.profile.auto.role === "fact_sales" ? "sales data" : profile.profile.auto.role === "dim_product" ? "products list" : "customers list"}).
        {profile.profile.auto.metrics_approved?.length > 0 && <> Metrics approved: {profile.profile.auto.metrics_approved.join(", ")}.</>}
        {" "}Check the columns below and change them if something is wrong.</p>}
      {profile.profile.auto?.status === "needs_review" && <p data-testid="auto-review" style={{ background: "#fff6e5", padding: 8, borderRadius: 6 }}>
        Needs your check: {profile.profile.auto.reason} Choose the right columns below, then approve.</p>}
      <h4>Proposed mapping</h4>
      {!profile.profile.suggested_dimension && <div data-testid="mapping">
        <p>Match each field to a column in this file. Gross profit needs a cost column; leave a field on "not in this file" if there is none.</p>
        {FACT_FIELDS.map(([k, label]) => { const sug = profile.profile.suggested_mapping?.[k]; return (
          <div key={k} style={{ margin: "4px 0" }}>
            <label>{label}: <select aria-label={label} value={mapping[k] || ""} onChange={e => setMapping(m => ({ ...m, [k]: e.target.value }))}>
              <option value="">not in this file</option>
              {profile.profile.columns.map((c: any) => <option key={c.name} value={c.name}>{c.name}</option>)}
            </select></label>
            {sug && !sug.needs_clarification && mapping[k] === sug.column && <span> suggested ({Math.round(sug.confidence * 100)}%)</span>}
            {sug?.needs_clarification && <b style={{ color: "#b00020" }}> {sug.needs_clarification}</b>}
          </div>); })}
      </div>}
      {profile.profile.suggested_dimension && Object.entries<any>(profile.profile.suggested_mapping).map(([k, v]) => <div key={k}>{k} ← {v.column} ({Math.round(v.confidence * 100)}%)</div>)}
      {profile.profile.suggested_dimension && <>
        <h4>This looks like a {profile.profile.suggested_dimension.label.toLowerCase()} list</h4>
        <div>{Object.entries<string>(profile.profile.suggested_dimension.mapping).map(([k, v]) => <div key={k}>{k} ← {v}</div>)}</div>
        <p><button onClick={approveDim}>Approve as {profile.profile.suggested_dimension.label.toLowerCase()} list</button></p></>}
      {!profile.profile.suggested_dimension && <p><button onClick={approve}>{profile.model_status === "approved" ? "Rebuild model with these columns" : "Approve and build model"}</button>
        {profile.model_status === "approved" && <b data-testid="model-state" style={{ color: "#1a7f37", marginLeft: 8 }}>Approved</b>}</p>}
      {note && <p role="status" data-testid="approve-note" style={{ fontWeight: 600, color: note.startsWith("Not saved") ? "#b00020" : "#1a7f37" }}>{note}</p>}
    </div>}
    {profile && quality && <div style={card} data-testid="quality">
      <h3>Data quality: {quality.overall}</h3>
      <table><thead><tr><th>Stage</th><th>Check</th><th>Result</th><th>Detail</th></tr></thead>
        <tbody>{quality.results.map((r: any) => <tr key={r.stage + r.rule}><td>{r.stage}</td><td>{r.rule}</td>
          <td style={{ color: r.status === "fail" ? "#b00020" : r.status === "warn" ? "#8a5a00" : "#1a7f37" }}>{r.status}</td><td>{r.message}</td></tr>)}</tbody></table>
    </div>}
    {profile && rels.length > 0 && <div style={card} data-testid="joins">
      <h3>Joins to sales</h3>
      <table><thead><tr><th>List</th><th>Sales key</th><th>Matched</th><th>Sales rows shown as Unassigned</th></tr></thead>
        <tbody>{rels.map((r: any) => <tr key={r.role}><td>{r.dataset}</td>
          <td>{r.sales_modelled ? `${r.fact_column} → ${r.dimension_key}` : "waiting for approved sales data"}</td>
          <td>{r.sales_modelled ? `${r.matched_keys} of ${r.sales_keys} (${Math.round(r.key_coverage * 100)}%)` : "–"}</td>
          <td>{r.sales_modelled ? r.rows_unassigned : "–"}</td></tr>)}</tbody></table>
    </div>}
    {profile && versions.length > 0 && <div style={card}>
      <h3>Schema versions</h3>
      {versions.map((v: any) => <div key={v.version}>v{v.version}: {v.columns.length} columns
        {v.changes && (v.changes.added?.length || v.changes.removed?.length || v.changes.type_changed?.length) ?
          <> — added {v.changes.added.join(", ") || "none"}; removed {v.changes.removed.join(", ") || "none"}; type changed {v.changes.type_changed.length}</> : null}</div>)}
    </div>}
  </>);
}

function LineagePanel({ name }: { name: string }) {
  const [t, setT] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setT(null); setErr(""); api(`/lineage/metrics/${name}`).then(setT).catch(e => setErr(e.message)); }, [name]);
  if (err) return <p role="alert">{err}</p>;
  if (!t) return <p>Loading…</p>;
  const when = (iso: string) => new Date(iso).toLocaleString();
  return (<div data-testid="lineage" style={{ background: "#f6f8fa", padding: 12, borderRadius: 6 }}>
    <p style={{ margin: "0 0 6px" }}><b>1. Source files</b> - which uploaded column feeds each field</p>
    <ul style={{ margin: "0 0 10px", paddingLeft: 18 }}>
      {t.columns.map((c: any) => <li key={c.field}>
        <code>{c.field}</code> {c.mapped
          ? <>&larr; column <code>{c.source_column}</code> of <b>{c.file?.filename}</b> (dataset {c.dataset.name}, uploaded {when(c.file.uploaded_at)}, checksum {c.file.sha256.slice(0, 12)}&hellip;)</>
          : <b style={{ color: "#b00020" }}>not mapped to any uploaded column</b>}</li>)}
    </ul>
    <p style={{ margin: "0 0 6px" }}><b>2. Models</b> - what the files were turned into</p>
    <ul style={{ margin: "0 0 10px", paddingLeft: 18 }}>
      {t.models.map((x: any) => <li key={x.role}>{x.label}: {x.built ? `built${x.rows != null ? `, ${x.rows} rows` : ""} from ${x.datasets.map((d: any) => d.file?.filename || d.name).join(", ")}` : "not built yet"}</li>)}
    </ul>
    <p style={{ margin: "0 0 6px" }}><b>3. Definition</b></p>
    <p style={{ margin: "0 0 10px" }}><code>{t.metric.aggregation}({t.metric.expression})</code>, version {t.metric.version}, {t.metric.status === "approved" ? "approved" : "needs approval"}.</p>
    <p style={{ margin: "0 0 6px" }}><b>4. Used by</b></p>
    <ul style={{ margin: 0, paddingLeft: 18 }}>
      <li>Reports: {t.used_by.reports.length ? t.used_by.reports.map((r: any) => r.title).join(", ") : "none"}</li>
      <li>Alerts: {t.used_by.alerts.length ? t.used_by.alerts.map((a: any) => a.name).join(", ") : "none"}</li>
      <li>Answers in the last 30 days: {t.used_by.answers_last_30_days}</li>
    </ul>
    {t.note && <p style={{ margin: "8px 0 0", color: "#b00020" }}>{t.note}</p>}
  </div>);
}

function MetricDetails({ m, onSaved }: { m: any; onSaved: () => void }) {
  const [owner, setOwner] = useState(m.owner || ""); const [unit, setUnit] = useState(m.unit || "");
  const [qs, setQs] = useState((m.example_questions || []).join("\n")); const [msg, setMsg] = useState("");
  const save = async () => {
    try { await api(`/metrics/${m.name}`, { method: "PATCH", body: JSON.stringify({ owner: owner || null, unit: unit || null,
      example_questions: qs.split("\n").map((x: string) => x.trim()).filter(Boolean) }) }); setMsg("Saved."); onSaved(); }
    catch (e: any) { setMsg(e.message); }
  };
  return (<div data-testid="metric-details">
    <label>Owner (who answers questions about this number)<input value={owner} onChange={e => setOwner(e.target.value)} maxLength={200} /></label>
    <label>Unit<select value={unit} onChange={e => setUnit(e.target.value)}><option value="">Not set</option><option value="currency">Currency</option>
      <option value="count">Count</option><option value="percent">Percent</option><option value="text">Text</option></select></label>
    <label>Example questions, one per line (up to 5)<textarea rows={3} value={qs} onChange={e => setQs(e.target.value)} /></label>
    <button onClick={save}>Save details</button> {msg && <small role="status">{msg}</small>}
    <small style={{ display: "block" }}>Changing these never changes the definition, version or approval. Administrators only.</small>
    <MetricScope m={m} onSaved={onSaved} />
  </div>);
}

function MetricScope({ m, onSaved }: { m: any; onSaved: () => void }) {
  const [from, setFrom] = useState(m.effective_from || ""); const [to, setTo] = useState(m.effective_to || "");
  const [filters, setFilters] = useState<{ field: string; value: string }[]>(m.default_filters || []); const [msg, setMsg] = useState("");
  const save = async () => {
    try { const r = await api(`/metrics/${m.name}/scope`, { method: "PUT", body: JSON.stringify({ default_filters: filters.filter(f => f.value.trim()), effective_from: from || null, effective_to: to || null }) });
      setMsg(r.status === "approved" ? "No change." : `Saved as version ${r.version}. Approve it again before it is used in answers.`); onSaved(); }
    catch (e: any) { setMsg(e.message); }
  };
  return (<fieldset style={{ marginTop: 10 }} data-testid="metric-scope"><legend>Scope (part of the definition)</legend>
    <label>Only count orders from<input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
    <label>Only count orders up to<input type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
    {filters.map((f, i) => <div key={i} style={{ display: "flex", gap: 6 }}>
      <select aria-label="Filter field" value={f.field} onChange={e => setFilters(v => v.map((x, j) => j === i ? { ...x, field: e.target.value } : x))}>
        {["product", "region", "customer", "category", "segment"].map(o => <option key={o}>{o}</option>)}</select>
      <input aria-label="Filter value" placeholder="equals" value={f.value} onChange={e => setFilters(v => v.map((x, j) => j === i ? { ...x, value: e.target.value } : x))} />
      <button style={{ background: "#6b7280" }} onClick={() => setFilters(v => v.filter((_, j) => j !== i))}>Remove</button></div>)}
    {filters.length < 3 && <button style={{ background: "#6b7280" }} onClick={() => setFilters(v => [...v, { field: "region", value: "" }])}>Add a default filter</button>}{" "}
    <button onClick={save}>Save scope</button> {msg && <small role="status">{msg}</small>}
    <small style={{ display: "block" }}>Saving a change raises the version and needs approval again. Every answer shows the scope as a caveat.</small>
  </fieldset>);
}

function Metrics() {
  const [rows, setRows] = useState<any[]>([]);
  const [msg, setMsg] = useState("");
  const [showing, setShowing] = useState("");   // metric whose lineage is open
  const [editing, setEditing] = useState("");
  const refresh = useCallback(() => api("/metrics").then(setRows), []);
  useEffect(() => { refresh().catch(e => setMsg(e.message)); }, [refresh]);
  const approve = async (name: string) => {
    try { await api(`/metrics/${name}/approve`, { method: "POST" }); setMsg(`Approved ${name}.`); await refresh(); }
    catch (e: any) { setMsg(e.message); }
  };
  return (<>
    <div style={card}>
      <p style={{ marginTop: 0 }}>Only approved metrics can be used in answers and dashboards. Approval needs an administrator.</p>
      {msg && <p role="status">{msg}</p>}
      <table><thead><tr><th>Metric</th><th>Definition</th><th>Formula</th><th>Status</th><th></th></tr></thead>
        <tbody>{rows.map(m => <tr key={m.name} data-metric={m.name}>
          <td>{m.label} <small>v{m.version}</small>{(m.owner || m.unit) && <div><small>{m.owner ? `Owner: ${m.owner}` : ""}{m.owner && m.unit ? " · " : ""}{m.unit ? `Unit: ${m.unit}` : ""}</small></div>}</td><td>{m.description}{(m.example_questions || []).map((q: string) => <div key={q}><small>e.g. {q}</small></div>)}</td><td><code>{m.expression}</code></td>
          <td>{m.status === "approved" ? "Approved" : "Needs approval"}</td>
          <td>{m.status !== "approved" && <button onClick={() => approve(m.name)}>Approve {m.label}</button>}{" "}
            <button style={{ background: "#6b7280" }} onClick={() => setShowing(showing === m.name ? "" : m.name)}>{showing === m.name ? "Hide lineage" : "Show lineage"}</button>{" "}
            <button style={{ background: "#6b7280" }} onClick={() => setEditing(editing === m.name ? "" : m.name)}>{editing === m.name ? "Close details" : "Edit details"}</button></td>
        </tr>).flatMap((tr, i) => [tr,
          ...(editing === rows[i].name ? [<tr key={`${rows[i].name}-edit`}><td colSpan={5}><MetricDetails m={rows[i]} onSaved={refresh} /></td></tr>] : []),
          ...(showing === rows[i].name ? [<tr key={`${rows[i].name}-lineage`}><td colSpan={5}><LineagePanel name={rows[i].name} /></td></tr>] : [])])}</tbody></table>
    </div></>);
}

function Explanation({ a }: { a: any }) {
  const money = (v: number) => Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return <div data-testid="explanation">
    <p style={{ fontWeight: 600, marginTop: 0 }} data-testid="explanation-headline">{a.headline}</p>
    {a.anomaly?.flagged && <p data-testid="anomaly" style={{ background: "#fff6e5", padding: 8, borderRadius: 6 }}>
      Unusual: {a.anomaly.month} was {money(a.anomaly.value)} against an average of {money(a.anomaly.baseline_mean)} over the previous {a.anomaly.baseline_months} months.</p>}
    {Object.entries<any[]>(a.drivers || {}).map(([dim, rows]) => <div key={dim}>
      <h4 style={{ margin: "12px 0 4px" }}>Where it changed, by {dim}</h4>
      <table data-testid={`drivers-${dim}`}><thead><tr><th>{dim}</th><th>Before</th><th>Now</th><th>Change</th><th>Share of total change</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.member}><td>{r.member}{r.status !== "changed" ? ` (${r.status})` : ""}</td><td>{money(r.previous)}</td><td>{money(r.current)}</td>
          <td style={{ color: r.change < 0 ? "#b00020" : r.change > 0 ? "#1a7f37" : undefined }}>{r.change > 0 ? "+" : ""}{money(r.change)}</td>
          <td>{r.share_of_change === null ? "-" : `${r.share_of_change}%`}</td></tr>)}</tbody></table></div>)}
    <details><summary>How this was calculated</summary>
      <p><b>{a.metric.label}</b>: {a.metric.definition} (<code>{a.metric.expression}</code>, v{a.metric.version})</p>
      <p>Compared {a.period.current.join(", ")} with {a.period.previous.join(", ")}. Data up to {a.freshness.latest_order_date}.</p>
      {a.sql.map((q: string, i: number) => <pre key={i}>{q}</pre>)}</details>
    {a.caveats.map((c: string) => <p key={c}><small>{c}</small></p>)}
  </div>;
}

function AnswerView({ a }: { a: any }) {
  if (a.outcome === "explanation") return <Explanation a={a} />;
  if (a.outcome === "scorecard") return <ScorecardTable a={a} />;
  if (a.outcome !== "answered") return <p>{a.message}</p>;
  return <>
    <table><thead><tr>{a.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{a.rows.map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j}>{String(v)}</td>)}</tr>)}</tbody></table>
    {a.truncated && <p><small>Showing the first {a.rows.length} of {a.rows_total} rows. Download the CSV for all of them.</small></p>}
    <details><summary>How this was calculated</summary>
      <p><b>{a.metric.label}</b>: {a.metric.definition} (<code>{a.metric.expression}</code>, v{a.metric.version})</p>
      <p>Data up to {a.freshness.latest_order_date}</p><pre>{a.sql}</pre></details>
    {(a.caveats || []).map((c: string) => <p key={c}><small>{c}</small></p>)}
  </>;
}

type Msg = { id?: string; q: string; a: any; feedback?: string | null };

function Ask() {
  const [q, setQ] = useState("");
  const [conv, setConv] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [hist, setHist] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [role, setRole] = useState("");
  const [note, setNote] = useState("");
  const [why, setWhy] = useState<number | null>(null);   // which answer is being marked "not helpful"
  const [reason, setReason] = useState("");
  const loadHist = useCallback(() => api("/conversations").then(setHist).catch(() => {}), []);
  useEffect(() => { loadHist(); api("/auth/me").then(r => setRole(r.role)).catch(() => {}); }, [loadHist]);

  const send = async () => {
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true); setQ(""); setNote("");
    try {
      let id = conv;
      if (!id) { id = (await api("/conversations", { method: "POST" })).id; setConv(id); }
      const a = await api(`/conversations/${id}/messages`, { method: "POST", body: JSON.stringify({ question: text }) })
        .catch(e => ({ outcome: "error", message: e.message }));
      setMsgs(m => [...m, { id: a.message_id, q: text, a }]);
      loadHist();
    } catch (e: any) { setNote(e.message); }
    finally { setBusy(false); }
  };
  const open = async (id: string) => {
    if (!id) return;
    try {
      const c = await api(`/conversations/${id}`);
      setConv(id); setNote(""); setWhy(null);
      setMsgs(c.messages.map((x: any) => ({ id: x.id, q: x.question, feedback: x.feedback,
        a: { ...x.answer, outcome: x.outcome, interpreted: x.interpreted } })));
    } catch (e: any) { setNote(e.message); }
  };
  const fresh = () => { setConv(""); setMsgs([]); setNote(""); setWhy(null); setQ(""); };
  const rate = async (i: number, rating: "up" | "down", comment?: string) => {
    const m = msgs[i];
    if (!m.id) return;
    try {
      await api(`/messages/${m.id}/feedback`, { method: "POST", body: JSON.stringify({ rating, comment: comment || undefined }) });
      setMsgs(list => list.map((x, k) => k === i ? { ...x, feedback: rating } : x));
      setWhy(null); setReason(""); setNote(rating === "up" ? "Thanks for the feedback." : "Thanks, noted.");
    } catch (e: any) { setNote(e.message); }
  };
  const download = async (m: Msg) => {
    try { await apiDownload(`/messages/${m.id}/export.csv`, `answer-${(m.id || "").slice(0, 8)}.csv`); setNote("CSV downloaded."); }
    catch (e: any) { setNote(e.message); }
  };
  const save = async (m: Msg) => {
    const question = m.a.interpreted || m.q;    // a follow-up is saved as the full question it meant
    try { await api("/reports", { method: "POST", body: JSON.stringify({ title: question.slice(0, 120), question }) }); setNote("Saved under Reports."); }
    catch (e: any) { setNote(e.message); }
  };
  const canExport = role === "admin" || role === "analyst";
  return (<>
    <div style={card}>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
        <button onClick={fresh} disabled={!msgs.length && !conv}>New conversation</button>
        {hist.length > 0 && <select aria-label="Earlier conversations" value="" onChange={e => open(e.target.value)} style={{ maxWidth: 320 }}>
          <option value="">Earlier conversations…</option>
          {hist.map(h => <option key={h.id} value={h.id}>{h.title} ({h.messages})</option>)}
        </select>}
      </div>
      <input style={{ width: "70%" }} disabled={busy} placeholder="e.g. Why has gross profit changed over the last 3 months? Or: net revenue by category"
        value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === "Enter" && send()} /> <button onClick={send} disabled={busy}>Ask</button>
      <p style={{ margin: "8px 0 0", fontSize: 13 }}>You can follow up, for example "and by region?", "what about the last 3 months?" or "same for gross profit".</p>
      {note && <p role="status" data-testid="chat-note" style={{ margin: "8px 0 0" }}>{note}</p>}
    </div>
    <div data-testid="chat">
      {msgs.map((m, i) => <div key={m.id || i} style={card} data-testid="chat-message">
        <p style={{ marginTop: 0 }}><b>You:</b> {m.q}</p>
        {m.a.interpreted && <p><small data-testid="understood">Understood as: {m.a.interpreted}</small></p>}
        <AnswerView a={m.a} />
        {m.id && (m.a.outcome === "answered" || m.a.outcome === "explanation") && <p style={{ marginBottom: 0 }}>
          <button onClick={() => save(m)}>Save as report</button>{" "}
          {m.a.outcome === "answered" && canExport && <><button onClick={() => download(m)}>Download CSV</button>{" "}</>}
          <button onClick={() => rate(i, "up")} aria-pressed={m.feedback === "up"} style={m.feedback === "up" ? { outline: "2px solid #1a7f37" } : undefined}>Helpful</button>{" "}
          <button onClick={() => setWhy(i)} aria-pressed={m.feedback === "down"} style={m.feedback === "down" ? { outline: "2px solid #b00020" } : undefined}>Not helpful</button>
        </p>}
        {why === i && <p><input style={{ width: "60%" }} placeholder="What was wrong? (optional)" maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />{" "}
          <button onClick={() => rate(i, "down", reason)}>Send</button> <button onClick={() => { setWhy(null); setReason(""); }}>Cancel</button></p>}
      </div>)}
    </div>
  </>);
}

function ResultTable({ a }: { a: any }) {
  if (a.outcome === "explanation") return <Explanation a={a} />;
  if (a.outcome !== "answered") return <p>{a.message}</p>;
  return <>
    <table><thead><tr>{a.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{a.rows.map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j}>{String(v)}</td>)}</tr>)}</tbody></table>
    <small>{a.metric.label} v{a.metric.version} — data up to {a.freshness.latest_order_date}</small>
    {a.caveats.map((c: string) => <div key={c}><small>{c}</small></div>)}
  </>;
}

const STATUS_LABEL: Record<string, string> = { on_track: "On track", at_risk: "At risk", off_track: "Off track", no_data: "No data yet", unavailable: "Not available" };
const STATUS_COLOUR: Record<string, string> = { on_track: "#166534", at_risk: "#92400e", off_track: "#b00020", no_data: "#6b7280", unavailable: "#6b7280" };
const fmtKpi = (v: number | undefined, unit: string) => v === undefined || v === null ? "-" : `${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}${unit === "percent" ? "%" : ""}`;

function ScorecardTable({ a, onDelete }: { a: any; onDelete?: (id: string) => void }) {
  if (!a.kpis.length) return <p>No KPIs yet.</p>;
  return (<table data-testid="scorecard"><thead><tr><th>KPI</th><th>Latest month</th><th>Target</th><th>Status</th><th>Change</th><th>Last 6 months</th>{onDelete && <th></th>}</tr></thead><tbody>
    {a.kpis.map((k: any) => <tr key={k.id}>
      <td><b>{k.name}</b>{k.owner && <><br /><small>Owner: {k.owner}</small></>}{k.description && <><br /><small>{k.description}</small></>}</td>
      <td>{k.status === "no_data" || k.status === "unavailable" ? <small>{k.message}</small> : <>{fmtKpi(k.value, k.unit)}<br /><small>{k.month}</small></>}</td>
      <td>{fmtKpi(k.target, k.unit)}<br /><small>{k.direction === "higher" ? "higher is better" : "lower is better"}</small></td>
      <td style={{ color: STATUS_COLOUR[k.status], fontWeight: 600 }}>{STATUS_LABEL[k.status]}{k.attainment != null && <><br /><small>{Math.round(k.attainment * 100)}% of target</small></>}</td>
      <td>{k.change_pct == null ? "-" : `${k.change_pct > 0 ? "+" : ""}${k.change_pct}%`}</td>
      <td><small>{(k.trend || []).map((t: any) => fmtKpi(t.value, k.unit)).join(" · ")}</small></td>
      {onDelete && <td><button onClick={() => onDelete(k.id)} style={{ background: "#6b7280" }}>Delete</button></td>}</tr>)}</tbody></table>);
}

function Kpis() {
  const [sc, setSc] = useState<any>(null);
  const [metrics, setMetrics] = useState<any[]>([]);
  const [canEdit, setCanEdit] = useState(false);
  const [open, setOpen] = useState(false);
  const [msg, setMsg] = useState("");
  const blank = { name: "", metric: "", denominator_metric: "", unit: "number", target: "", direction: "higher", owner: "", description: "" };
  const [f, setF] = useState<any>(blank);
  const load = useCallback(() => api("/kpis").then(setSc).catch(e => setMsg(e.message)), []);
  useEffect(() => {
    load();
    api("/metrics").then(r => { const ok = r.filter((x: any) => x.status === "approved"); setMetrics(ok); setF((v: any) => ({ ...v, metric: v.metric || ok[0]?.name || "" })); }).catch(() => {});
    api("/auth/me").then(r => setCanEdit(r.role === "admin" || r.role === "analyst")).catch(() => {});
  }, [load]);
  const save = async () => {
    try {
      await api("/kpis", { method: "POST", body: JSON.stringify({ ...f, target: Number(f.target), denominator_metric: f.denominator_metric || null }) });
      setF({ ...blank, metric: metrics[0]?.name || "" }); setOpen(false); setMsg(""); await load();
    } catch (e: any) { setMsg(e.message); }
  };
  const del = async (id: string) => { try { await api(`/kpis/${id}`, { method: "DELETE" }); await load(); } catch (e: any) { setMsg(e.message); } };
  const saveReport = async () => { try { await api("/reports/scorecard", { method: "POST" }); setMsg("Saved as a report: find it below, where you can e-mail it weekly or monthly."); } catch (e: any) { setMsg(e.message); } };
  if (!sc) return null;
  return (<div style={card} data-testid="kpis">
    <h3 style={{ marginTop: 0 }}>KPIs</h3>
    <small>A KPI is an approved metric (or one divided by another, like gross margin) with a monthly target. It is judged on complete months and uses the same governed numbers as everything else.</small>
    {sc.kpis.length > 0 && <p><small>{sc.counts.on_track} on track · {sc.counts.at_risk} at risk · {sc.counts.off_track} off track</small></p>}
    <ScorecardTable a={sc} onDelete={canEdit ? del : undefined} />
    {canEdit && !open && <p><button onClick={() => setOpen(true)}>Define a KPI</button>{" "}{sc.kpis.length > 0 && <button onClick={saveReport} style={{ background: "#6b7280" }}>Save scorecard as a report</button>}</p>}
    {open && <div style={{ display: "grid", gap: 6, maxWidth: 520 }}>
      <input aria-label="KPI name" placeholder="Name, e.g. Gross margin" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} />
      <select aria-label="KPI metric" value={f.metric} onChange={e => setF({ ...f, metric: e.target.value })}>{metrics.map(x => <option key={x.name} value={x.name}>{x.label}</option>)}</select>
      <select aria-label="Divide by" value={f.denominator_metric} onChange={e => setF({ ...f, denominator_metric: e.target.value, unit: e.target.value && f.unit === "number" ? "percent" : f.unit })}>
        <option value="">Use the metric as it is</option>{metrics.filter(x => x.name !== f.metric).map(x => <option key={x.name} value={x.name}>…divided by {x.label}</option>)}</select>
      <select aria-label="Unit" value={f.unit} onChange={e => setF({ ...f, unit: e.target.value })}><option value="number">Number</option><option value="currency">Money</option><option value="percent">Percent (needs “divided by”)</option></select>
      <input aria-label="Monthly target" placeholder={f.unit === "percent" ? "Monthly target, e.g. 35 for 35%" : "Monthly target"} inputMode="decimal" value={f.target} onChange={e => setF({ ...f, target: e.target.value })} />
      <select aria-label="Direction" value={f.direction} onChange={e => setF({ ...f, direction: e.target.value })}><option value="higher">Higher is better</option><option value="lower">Lower is better</option></select>
      <input aria-label="Owner" placeholder="Owner (optional), e.g. Sales manager" value={f.owner} onChange={e => setF({ ...f, owner: e.target.value })} />
      <input aria-label="Description" placeholder="What it means (optional)" maxLength={300} value={f.description} onChange={e => setF({ ...f, description: e.target.value })} />
      <span><button onClick={save} disabled={!f.name.trim() || !f.target}>Save KPI</button>{" "}<button onClick={() => setOpen(false)} style={{ background: "#6b7280" }}>Cancel</button></span></div>}
    {msg && <p role="alert">{msg}</p>}
  </div>);
}

function ReportLibrary({ onSaved }: { onSaved: () => void }) {
  const [lib, setLib] = useState<any[]>([]);
  const [msg, setMsg] = useState("");
  const [canEdit, setCanEdit] = useState(false);
  useEffect(() => { api("/reports/library").then(setLib).catch(() => {}); api("/auth/me").then(r => setCanEdit(r.role === "admin" || r.role === "analyst")).catch(() => {}); }, []);
  const add = async (x: any) => {
    try {
      if (x.key === "scorecard") await api("/reports/scorecard", { method: "POST" });
      else await api("/reports", { method: "POST", body: JSON.stringify({ title: x.title, question: x.question }) });
      setMsg(`Saved “${x.title}”.`); onSaved();
    } catch (e: any) { setMsg(`${x.title}: ${e.message}`); }
  };
  if (!lib.length) return null;
  const cats = Array.from(new Set(lib.map(x => x.category)));
  return (<details style={card} data-testid="report-library"><summary><b>Report library</b> <small>ready-made reports you can add with one click</small></summary>
    {cats.map(c => <div key={c}><h4 style={{ marginBottom: 4 }}>{c}</h4>
      {lib.filter(x => x.category === c).map(x => <p key={x.key} style={{ margin: "4px 0" }}><b>{x.title}</b> <small>{x.description}{!x.available && " (waiting for its metric to be approved)"}</small>{" "}
        {canEdit && x.available && <button onClick={() => add(x)}>Add</button>}</p>)}</div>)}
    {msg && <p role="status">{msg}</p>}
  </details>);
}

function Reports() {
  const [rows, setRows] = useState<any[]>([]);
  const [result, setResult] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const refresh = useCallback(() => api("/reports").then(setRows), []);
  useEffect(() => { refresh().catch(e => setMsg(e.message)); }, [refresh]);
  const run = async (id: string) => setResult(await api(`/reports/${id}/run`).catch(e => ({ outcome: "error", message: e.message })));
  const setSched = async (id: string, v: string) => { try { await api(`/reports/${id}/schedule`, { method: "PUT", body: JSON.stringify({ schedule: v || null }) }); setMsg(v ? `This report will be e-mailed to you ${v}.` : "E-mail schedule removed."); await refresh(); } catch (e: any) { setMsg(e.message); } };
  const sendNow = async (id: string) => { try { await api(`/reports/${id}/send`, { method: "POST" }); setMsg("Sent to your e-mail address."); } catch (e: any) { setMsg(e.message); } };
  const del = async (id: string) => { try { await api(`/reports/${id}`, { method: "DELETE" }); setResult(null); await refresh(); } catch (e: any) { setMsg(e.message); } };
  return (<>
    <Kpis />
    <Recommendations />
    <Forecast />
    <Summaries />
    <ReportLibrary onSaved={() => refresh().catch(() => {})} />
    <div style={card}>
      <p style={{ marginTop: 0 }}>Reports are saved questions. Each run uses the current approved metric definitions and data.</p>
      {msg && <p role="alert">{msg}</p>}
      {!rows.length && <p>No reports yet. Ask a question under Ask Your Data and choose Save as report.</p>}
      <table><tbody>{rows.map(r => <tr key={r.id}><td><b>{r.title}</b><br /><small>{r.question}</small></td>
        <td><button onClick={() => run(r.id)}>Run</button> <button onClick={() => del(r.id)}>Delete</button>
          {r.mine && <> <select aria-label={`E-mail schedule for ${r.title}`} value={r.schedule || ""} onChange={e => setSched(r.id, e.target.value)}><option value="">No e-mail</option><option value="weekly">E-mail weekly</option><option value="monthly">E-mail monthly</option></select>
          {" "}<button onClick={() => sendNow(r.id)} style={{ background: "#6b7280" }}>E-mail me now</button></>}</td></tr>)}</tbody></table>
    </div>
    {result && <div style={card} data-testid="report-result"><h3 style={{ marginTop: 0 }}>{result.title}</h3><ResultTable a={result} /></div>}
  </>);
}

function Alerts() {
  const [rows, setRows] = useState<any[]>([]);
  const [metrics, setMetrics] = useState<any[]>([]);
  const [f, setF] = useState({ name: "", metric: "", comparison: "below", threshold: "" });
  const [msg, setMsg] = useState("");
  const refresh = useCallback(() => api("/alerts").then(setRows), []);
  useEffect(() => {
    let live = true;  // ignore responses that arrive after the screen was left or the effect re-ran
    refresh().catch(e => setMsg(e.message));
    api("/metrics").then(ms => {
      if (!live) return;
      const ok = ms.filter((x: any) => x.status === "approved");
      setMetrics(ok);
      setF(v => ({ ...v, metric: v.metric || ok[0]?.name || "" }));  // never overwrite a choice the user already made
    }).catch(() => {});
    return () => { live = false; };
  }, [refresh]);
  const create = async () => {
    try { await api("/alerts", { method: "POST", body: JSON.stringify({ ...f, threshold: Number(f.threshold) }) }); setMsg("Alert created."); setF({ ...f, name: "", threshold: "" }); await refresh(); }
    catch (e: any) { setMsg(e.message); }
  };
  const check = async () => { try { await api("/alerts/evaluate", { method: "POST" }); await refresh(); setMsg("Checked."); } catch (e: any) { setMsg(e.message); } };
  const del = async (id: string) => { try { await api(`/alerts/${id}`, { method: "DELETE" }); await refresh(); } catch (e: any) { setMsg(e.message); } };
  return (<>
    <div style={card}>
      <h3 style={{ marginTop: 0 }}>New alert</h3>
      <input placeholder="Name, e.g. Profit below target" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} />
      <select value={f.metric} disabled={!metrics.length} onChange={e => setF(v => ({ ...v, metric: e.target.value }))} style={{ marginRight: 8 }}>{metrics.map(m => <option key={m.name} value={m.name}>{m.label}</option>)}</select>
      <select value={f.comparison} onChange={e => setF(v => ({ ...v, comparison: e.target.value }))} style={{ marginRight: 8 }}><option value="below">is below</option><option value="above">is above</option></select>
      <input placeholder="Threshold" value={f.threshold} onChange={e => setF({ ...f, threshold: e.target.value })} />
      <button onClick={create} disabled={!f.metric || !f.name || f.threshold === "" || Number.isNaN(Number(f.threshold))}>Create alert</button>
      {msg && <p role="status">{msg}</p>}
    </div>
    <div style={card}>
      <p style={{ marginTop: 0 }}><button onClick={check}>Check now</button> <small>Alerts are also checked automatically about once an hour by the background worker, and you see a banner on Home when one is triggered.</small></p>
      <table><thead><tr><th>Alert</th><th>Rule</th><th>Last value</th><th>State</th><th>Last checked</th><th></th></tr></thead>
        <tbody>{rows.map(a => <tr key={a.id} data-alert={a.name}><td>{a.name}</td><td>{a.metric} {a.comparison} {a.threshold}</td>
          <td>{a.last_value ?? "–"}</td>
          <td style={{ color: a.last_state === "triggered" ? "#b00020" : a.last_state === "error" ? "#8a5a00" : "#1a7f37" }}>{a.last_state ?? "not checked"}</td>
          <td>{a.last_checked_at ? new Date(a.last_checked_at).toLocaleString() : "–"}</td>
          <td><button onClick={() => del(a.id)}>Delete</button></td></tr>)}</tbody></table>
    </div></>);
}

function Activity() {
  const [events, setEvents] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [usage, setUsage] = useState<any>(null);
  const [fb, setFb] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api("/feedback/summary").then(setFb).catch(() => {});
    api("/jobs").then(setJobs).catch(() => {});
    api("/usage").then(setUsage).catch(() => {});
    api("/activity").then(setEvents).catch(e => setErr(e.message));
  }, []);
  return (<>
    {usage && <div style={card} data-testid="usage"><h3 style={{ marginTop: 0 }}>Usage</h3>
      {usage.files} files, {usage.datasets} datasets, {usage.rows_loaded} rows loaded, {usage.reports} reports, {usage.alerts} alerts. Questions in the last 30 days: {usage.questions_last_30_days.answered} answered, {usage.questions_last_30_days.refusal} refused.
      {usage.quota && <div data-testid="plan-limits" style={{ marginTop: 8 }}>
        <p style={{ margin: "0 0 4px" }}>Plan: <b>{usage.quota.plan}</b> (placeholder limits, 0 = unlimited)</p>
        <table><thead><tr><th>What</th><th>Used</th><th>Limit</th></tr></thead><tbody>
          {([["uploads", "Files uploaded (30 days)"], ["rows", "Rows loaded (30 days)"], ["questions", "Questions (24 hours)"], ["users", "People"], ["documents", "Knowledge documents"], ["ai_tokens", "AI tokens (this month)"]] as [string, string][]).map(([k, label]) =>
            <tr key={k}><td>{label}</td><td>{Number(usage.quota.used[k]).toLocaleString()}</td><td>{usage.quota.limits[k] ? Number(usage.quota.limits[k]).toLocaleString() : "unlimited"}</td></tr>)}
        </tbody></table></div>}</div>}
    {fb && <div style={card} data-testid="feedback"><h3 style={{ marginTop: 0 }}>Answer feedback</h3>
      <p>{fb.helpful} marked helpful, {fb.not_helpful} marked not helpful.</p>
      {fb.recent_not_helpful.length > 0 && <table><thead><tr><th>Question</th><th>What was wrong</th><th>When</th></tr></thead>
        <tbody>{fb.recent_not_helpful.map((x: any, i: number) => <tr key={i}><td>{x.question}</td><td>{x.comment || "-"}</td><td>{new Date(x.created_at).toLocaleString()}</td></tr>)}</tbody></table>}</div>}
    <div style={card}><h3 style={{ marginTop: 0 }}>Upload jobs</h3>
      {!jobs.length ? <p>No uploads yet.</p> : <table><thead><tr><th>File</th><th>Status</th><th>Rows</th><th>When</th></tr></thead>
        <tbody>{jobs.map(j => <tr key={j.id}><td>{j.filename}</td><td>{j.status}{j.error_message ? `: ${j.error_message}` : ""}</td><td>{j.rows_loaded}</td><td>{new Date(j.created_at).toLocaleString()}</td></tr>)}</tbody></table>}</div>
    <div style={card}><h3 style={{ marginTop: 0 }}>Activity log</h3>
      {err ? <p>{err}</p> : <table><thead><tr><th>When</th><th>Action</th><th>Detail</th></tr></thead>
        <tbody>{events.map(e => <tr key={e.id}><td>{new Date(e.created_at).toLocaleString()}</td><td>{e.action}</td><td><small>{JSON.stringify(e.detail)}</small></td></tr>)}</tbody></table>}</div>
  </>);
}

function AccountSecurity({ onLoaded }: { onLoaded?: (me: any) => void }) {
  const [me, setMe] = useState<any>(null);
  const [setup, setSetup] = useState<any>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [code, setCode] = useState("");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [msg, setMsg] = useState("");
  const load = useCallback(() => api("/auth/me").then(r => { setMe(r); onLoaded?.(r); }).catch(e => setMsg(e.message)), [onLoaded]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {   // the organisation policy may have just been changed in the settings form above
    const again = () => { load(); };
    window.addEventListener("settings-saved", again);
    return () => window.removeEventListener("settings-saved", again);
  }, [load]);
  const begin = async () => { try { setSetup(await api("/auth/mfa/setup", { method: "POST" })); setMsg(""); } catch (e: any) { setMsg(e.message); } };
  const enable = async () => {
    try { const r = await api("/auth/mfa/enable", { method: "POST", body: JSON.stringify({ code }) }); setCodes(r.recovery_codes); setSetup(null); setCode(""); await load(); setMsg("Two-step sign-in is on."); }
    catch (e: any) { setMsg(e.message); }
  };
  const disable = async () => {
    try { await api("/auth/mfa/disable", { method: "POST", body: JSON.stringify({ password: pw.current_password, code }) }); setCode(""); setCodes([]); await load(); setMsg("Two-step sign-in is off."); }
    catch (e: any) { setMsg(e.message); }
  };
  const changePw = async () => {
    try { await api("/auth/change-password", { method: "POST", body: JSON.stringify(pw) }); setPw({ current_password: "", new_password: "" }); setMsg("Password changed."); }
    catch (e: any) { setMsg(e.message); }
  };
  if (!me) return <div style={card}>{msg || "Loading…"}</div>;
  return (<div style={card} data-testid="security">
    <h3 style={{ marginTop: 0 }}>Your sign-in</h3>
    <p>{me.email} — two-step sign-in is <b>{me.mfa_enabled ? "on" : "off"}</b>{me.mfa_enabled ? ` (${me.recovery_codes_left} recovery codes left)` : ""}.</p>
    {me.mfa_required && <p data-testid="mfa-required-note"><b>Your organisation requires two-step sign-in.</b>{me.mfa_enabled ? " It cannot be turned off." : " Set it up below to continue."}</p>}
    {!me.mfa_enabled && !setup && <button onClick={begin}>Set up two-step sign-in</button>}
    {setup && <div>
      <p>Add this key to an authenticator app (Microsoft Authenticator, Google Authenticator, 1Password…), then enter the 6-digit code it shows.</p>
      <p>Key: <code data-testid="mfa-secret">{setup.secret}</code></p>
      <p><small>Or open this link on your phone: <code>{setup.otpauth_uri}</code></small></p>
      <input placeholder="6-digit code" value={code} onChange={e => setCode(e.target.value)} />
      <button onClick={enable} disabled={code.trim().length < 6}>Turn on</button></div>}
    {codes.length > 0 && <div data-testid="recovery-codes"><p><b>Recovery codes</b> — save them now. Each works once and they are not shown again.</p>
      <pre>{codes.join("\n")}</pre></div>}
    {me.mfa_enabled && !me.mfa_required && <div><p>To turn it off, enter your password and a current code.</p>
      <input type="password" placeholder="Current password" value={pw.current_password} onChange={e => setPw({ ...pw, current_password: e.target.value })} />
      <input placeholder="Authenticator or recovery code" value={code} onChange={e => setCode(e.target.value)} />
      <button onClick={disable}>Turn off</button></div>}
    <h4>Change password</h4>
    <input type="password" placeholder="Current password" value={pw.current_password} onChange={e => setPw({ ...pw, current_password: e.target.value })} />
    <input type="password" placeholder="New password (10+ characters)" value={pw.new_password} onChange={e => setPw({ ...pw, new_password: e.target.value })} />
    <button onClick={changePw} disabled={!pw.current_password || pw.new_password.length < 10}>Change password</button>
    {msg && <p role="status">{msg}</p>}
  </div>);
}

function Users() {
  const [rows, setRows] = useState<any[] | null>(null);
  const [f, setF] = useState({ email: "", password: "", role: "viewer" });
  const [msg, setMsg] = useState("");
  const [erasing, setErasing] = useState("");
  const [inv, setInv] = useState<any[]>([]);
  const [invF, setInvF] = useState({ email: "", role: "viewer" });
  const [link, setLink] = useState("");
  const loadInv = useCallback(() => api("/invitations").then(setInv).catch(() => {}), []);
  const load = useCallback(() => { loadInv(); return api("/users").then(setRows).catch(e => setMsg(e.message)); }, [loadInv]);
  useEffect(() => { load(); }, [load]);
  const sendInvite = async () => {
    try {
      const r = await api("/invitations", { method: "POST", body: JSON.stringify(invF) });
      setLink(r.link || ""); setMsg(r.email_sent ? `Invitation e-mailed to ${invF.email}.` : `No mail server is set up: share this link with ${invF.email} securely (shown once).`);
      setInvF({ email: "", role: "viewer" }); await loadInv();
    } catch (e: any) { setMsg(e.message); }
  };
  const revoke = async (id: string) => { try { await api(`/invitations/${id}`, { method: "DELETE" }); await loadInv(); } catch (e: any) { setMsg(e.message); } };
  const add = async () => {
    try { await api("/users", { method: "POST", body: JSON.stringify(f) }); setMsg(`Added ${f.email}. Share the password securely; they can change it after signing in.`); setF({ email: "", password: "", role: "viewer" }); await load(); }
    catch (e: any) { setMsg(e.message); }
  };
  const patch = async (id: string, body: any) => { try { await api(`/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }); await load(); } catch (e: any) { setMsg(e.message); } };
  const erase = async (id: string, email: string) => {
    try { await api(`/users/${id}`, { method: "DELETE" }); setErasing(""); setMsg(`Erased ${email}.`); await load(); }
    catch (e: any) { setErasing(""); setMsg(e.message); }
  };
  if (!rows) return <div style={card}>{msg || "Users are visible to administrators only."}</div>;
  return (<div style={card} data-testid="users">
    <h3 style={{ marginTop: 0 }}>People</h3>
    <table><thead><tr><th>Email</th><th>Role</th><th>Two-step</th><th>Status</th><th></th></tr></thead>
      <tbody>{rows.map(u => <tr key={u.id} data-user={u.email}><td>{u.email}</td>
        <td><select value={u.role} onChange={e => patch(u.id, { role: e.target.value })}><option>admin</option><option>analyst</option><option>viewer</option></select></td>
        <td>{u.mfa_enabled ? "on" : "off"}</td><td>{u.active ? "active" : "deactivated"}</td>
        <td><button onClick={() => patch(u.id, { active: !u.active })}>{u.active ? "Deactivate" : "Reactivate"}</button>{" "}
          {u.mfa_enabled && <><button onClick={() => patch(u.id, { reset_mfa: true })} style={{ background: "#6b7280" }} title="Use when someone loses their phone: they set it up again at next sign-in">Reset two-step</button>{" "}</>}
          {erasing === u.id
            ? <><button onClick={() => erase(u.id, u.email)} style={{ background: "#b00020" }}>Confirm erase</button> <button onClick={() => setErasing("")}>Cancel</button></>
            : <button onClick={() => setErasing(u.id)} style={{ background: "#6b7280" }}>Erase</button>}</td></tr>)}</tbody></table>
    <small>Erasing removes the person's e-mail, password and sign-in links permanently; the activity log keeps only an anonymous id.</small>
    <h4>Invite a person</h4>
    <input placeholder="Email" aria-label="Invite email" value={invF.email} onChange={e => setInvF({ ...invF, email: e.target.value })} />
    <select value={invF.role} aria-label="Invite role" onChange={e => setInvF({ ...invF, role: e.target.value })}><option>viewer</option><option>analyst</option><option>admin</option></select>{" "}
    <button onClick={sendInvite} disabled={!invF.email}>Send invitation</button>
    {link && <p><input readOnly value={link} aria-label="Invitation link" onFocus={e => e.currentTarget.select()} /></p>}
    {inv.filter(i => i.status === "pending").length > 0 && <table><thead><tr><th>Pending invitations</th><th>Role</th><th>Expires</th><th></th></tr></thead>
      <tbody>{inv.filter(i => i.status === "pending").map(i => <tr key={i.id}><td>{i.email}</td><td>{i.role}</td><td>{i.expires_at.slice(0, 10)}</td>
        <td><button onClick={() => revoke(i.id)} style={{ background: "#6b7280" }}>Revoke</button></td></tr>)}</tbody></table>}
    <h4>Add a person with a password</h4>
    <input placeholder="Email" value={f.email} onChange={e => setF({ ...f, email: e.target.value })} />
    <input type="password" placeholder="Initial password (10+ characters)" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} />
    <select value={f.role} onChange={e => setF({ ...f, role: e.target.value })}><option>viewer</option><option>analyst</option><option>admin</option></select>{" "}
    <button onClick={add} disabled={!f.email || f.password.length < 10}>Add person</button>
    {msg && <p role="status">{msg}</p>}
  </div>);
}

function CustomRules() {
  const [d, setD] = useState<any>(null);
  const [rules, setRules] = useState<any[]>([]);
  const [msg, setMsg] = useState("");
  const [res, setRes] = useState<any[]>([]);
  const [admin, setAdmin] = useState(false);
  useEffect(() => {
    api("/quality-rules/custom").then(r => { setD(r); setRules(r.rules); }).catch(e => setMsg(e.message));
    api("/auth/me").then(r => setAdmin(r.role === "admin")).catch(() => {});
  }, []);
  if (!d) return null;
  const upd = (i: number, k: string, v: any) => setRules(rules.map((r, j) => j === i ? { ...r, [k]: v } : r));
  const needsValue = (c: string) => ["min", "max", "one_of", "not_before", "not_above"].includes(c);
  const payload = () => rules.map(r => ({ ...r, value: r.check === "one_of" && typeof r.value === "string" ? r.value.split(",").map((x: string) => x.trim()).filter(Boolean) : r.value }));
  const test = async () => { try { setRes((await api("/quality-rules/custom/test", { method: "POST", body: JSON.stringify({ rules: payload() }) })).results); setMsg(""); } catch (e: any) { setMsg(e.message); } };
  const save = async () => { try { setRules((await api("/quality-rules/custom", { method: "PUT", body: JSON.stringify({ rules: payload() }) })).rules); setMsg("Saved. Rules apply to models built from now on."); } catch (e: any) { setMsg(e.message); } };
  return (<div style={card} data-testid="custom-rules">
    <h3 style={{ marginTop: 0 }}>Your own data checks</h3>
    <small>Pick a column and a check; the result appears with the other quality results when a model is built. Up to {d.max}.</small>
    {rules.map((r, i) => (<p key={i} style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
      <input aria-label="Rule name" placeholder="Name" value={r.name} disabled={!admin} onChange={e => upd(i, "name", e.target.value)} style={{ width: 150 }} />
      <select aria-label="Column" value={r.column} disabled={!admin} onChange={e => upd(i, "column", e.target.value)}>{d.columns.map((c: string) => <option key={c}>{c}</option>)}</select>
      <select aria-label="Check" value={r.check} disabled={!admin} onChange={e => upd(i, "check", e.target.value)}>{d.checks.map((c: string) => <option key={c}>{c}</option>)}</select>
      {needsValue(r.check) && <input aria-label="Value" placeholder={r.check === "one_of" ? "a, b, c" : r.check === "not_before" ? "2020-01-01" : r.check === "not_above" ? "net_sales" : "number"} disabled={!admin}
        value={Array.isArray(r.value) ? r.value.join(", ") : r.value ?? ""} onChange={e => upd(i, "value", e.target.value)} style={{ width: 160 }} />}
      <select aria-label="If broken" value={r.severity} disabled={!admin} onChange={e => upd(i, "severity", e.target.value)}><option>warn</option><option>fail</option></select>
      {admin && <button onClick={() => setRules(rules.filter((_, j) => j !== i))} style={{ background: "#6b7280" }}>Remove</button>}</p>))}
    {admin && <p><button onClick={() => setRules([...rules, { name: "", column: d.columns[0], check: "not_blank", value: null, severity: "warn" }])} disabled={rules.length >= d.max}>Add a check</button>{" "}
      <button onClick={test}>Try on current data</button> <button onClick={save}>Save</button></p>}
    {res.map(x => <p key={x.rule}><small>{x.status === "pass" ? "✓" : x.status === "fail" ? "✗" : "!"} {x.message}</small></p>)}
    {msg && <p role="status">{msg}</p>}
  </div>);
}

function QualityRules() {
  const [f, setF] = useState<any>(null); const [msg, setMsg] = useState("");
  useEffect(() => { api("/quality-rules").then(r => setF({ ...r.settings, note: r.note })).catch(e => setMsg(e.message)); }, []);
  if (!f) return msg ? <div style={card} role="alert">{msg}</div> : null;
  const pct = (k: string) => <input type="number" min={0} max={100} style={{ width: 80, display: "inline" }} aria-label={k}
    value={Math.round(f[k] * 1000) / 10} onChange={e => setF({ ...f, [k]: Number(e.target.value) / 100 })} />;
  const sev = (k: string) => <select aria-label={k} value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })}>
    <option value="off">Do not check</option><option value="warn">Warn</option><option value="fail">Fail</option></select>;
  const save = async () => {
    try { const { note, ...body } = f; const r = await api("/quality-rules", { method: "PUT", body: JSON.stringify(body) }); setF({ ...r.settings, note }); setMsg("Saved."); }
    catch (e: any) { setMsg(e.message); }
  };
  return (<div style={card} data-testid="quality-rules">
    <h3 style={{ marginTop: 0 }}>Data-quality limits</h3>
    <p>A column blank in more than {pct("null_warn")} % of rows gets a warning, and above {pct("null_fail")} % a failure.</p>
    <p>If more than {pct("reject_fail")} % of rows are quarantined, the file fails.</p>
    <p>Latest order older than <input type="number" min={1} max={3650} style={{ width: 80, display: "inline" }} aria-label="stale_days" value={f.stale_days}
      onChange={e => setF({ ...f, stale_days: Number(e.target.value) })} /> days is flagged as stale.</p>
    <p>Negative sales (refunds): {sev("negative_sales")} &nbsp; Repeated order IDs: {sev("duplicate_order_ids")}</p>
    <button onClick={save}>Save limits</button> {msg && <span role="status">{msg}</span>}
    <small style={{ display: "block", marginTop: 6 }}>{f.note}</small>
  </div>);
}

function YourData() {
  const [raw, setRaw] = useState(false);
  const [msg, setMsg] = useState("");
  const [d, setD] = useState({ confirm_name: "", password: "", code: "" });
  const exportAll = async () => {
    setMsg("Preparing export…");
    try { await apiDownload(`/export/tenant?include_raw=${raw}`, "datapilot-export.zip"); setMsg("Export downloaded."); }
    catch (e: any) { setMsg(e.message); }
  };
  const del = async () => {
    try {
      await api("/tenant/delete", { method: "POST", body: JSON.stringify({ confirm_name: d.confirm_name, password: d.password, ...(d.code ? { code: d.code } : {}) }) });
      setToken(""); window.location.reload();
    } catch (e: any) { setMsg(e.message); }
  };
  return (<>
    <div style={card} data-testid="export">
      <h3 style={{ marginTop: 0 }}>Export your data</h3>
      <p>Download everything we hold for your organisation: records as JSON, modelled tables as CSV, and (optionally) your original uploads. Passwords and sign-in secrets are never included.</p>
      <label style={{ display: "inline-block", marginRight: 12 }}><input type="checkbox" checked={raw} onChange={e => setRaw(e.target.checked)} style={{ display: "inline", width: "auto", marginRight: 6 }} />Include original uploaded files</label>
      <button onClick={exportAll}>Download export</button> {msg && <span role="status">{msg}</span>}
    </div>
    <div style={{ ...card, border: "1px solid #e0b4b4" }} data-testid="danger">
      <h3 style={{ marginTop: 0, color: "#b00020" }}>Delete this organisation</h3>
      <p>Permanently erases all data, files, reports and people in this organisation. This cannot be undone. Export your data first if you need a copy.</p>
      <input placeholder="Type the organisation name exactly" value={d.confirm_name} onChange={e => setD({ ...d, confirm_name: e.target.value })} />
      <input type="password" placeholder="Your password" value={d.password} onChange={e => setD({ ...d, password: e.target.value })} />
      <input placeholder="Two-step code or recovery code (if you use two-step sign-in)" value={d.code} onChange={e => setD({ ...d, code: e.target.value })} />
      <button onClick={del} disabled={!d.confirm_name || !d.password} style={{ background: "#b00020" }}>Delete organisation and all data</button>
    </div>
  </>);
}

function Classification() {
  const [c, setC] = useState<any>(null); const [metrics, setMetrics] = useState<any[]>([]); const [msg, setMsg] = useState("");
  useEffect(() => { Promise.all([api("/classification"), api("/metrics")]).then(([a, b]) => { setC(a); setMetrics(b); }).catch(e => setMsg(e.message)); }, []);
  if (!c) return msg ? <div style={card}><small role="alert">{msg}</small></div> : null;
  const set = (kind: "fields" | "metrics", name: string, level: string) => setC((v: any) => ({ ...v, [kind]: { ...v[kind], [name]: level } }));
  const save = async () => { try { const r = await api("/classification", { method: "PUT", body: JSON.stringify({ fields: c.fields, metrics: c.metrics }) }); setC((v: any) => ({ ...v, ...r })); setMsg("Saved."); } catch (e: any) { setMsg(e.message); } };
  const pick = (kind: "fields" | "metrics", name: string) => (
    <select aria-label={`Classification of ${name}`} value={c[kind][name] || "public"} onChange={e => set(kind, name, e.target.value)}>
      {c.levels.map((l: string) => <option key={l} value={l}>{l} ({c.needs_role[l]} and above)</option>)}</select>);
  return (<div style={card} data-testid="classification"><h3 style={{ marginTop: 0 }}>Data classification</h3>
    <p style={{ marginTop: 0 }}>Restrict who can group by, filter on or ask for a field or metric. Public and internal: everyone. Confidential: analysts and administrators. Restricted: administrators only.</p>
    <table><thead><tr><th>Field or metric</th><th>Classification</th></tr></thead><tbody>
      {c.fields_available.map((f: string) => <tr key={f}><td>Field: {f}</td><td>{pick("fields", f)}</td></tr>)}
      {metrics.map((x: any) => <tr key={x.name}><td>Metric: {x.label}</td><td>{pick("metrics", x.name)}</td></tr>)}</tbody></table>
    <button onClick={save}>Save classification</button> {msg && <small role="status">{msg}</small>}</div>);
}

function ProductAnalytics() {
  const [a, setA] = useState<any>(null);
  useEffect(() => { api("/analytics/product").then(setA).catch(() => {}); }, []);
  if (!a) return null;
  const mins = (v: number | null) => v === null || v === undefined ? "not yet" : v < 60 ? `${v} min` : `${(v / 60).toFixed(1)} h`;
  return (<div style={card} data-testid="product-analytics"><h3 style={{ marginTop: 0 }}>How your organisation uses DataPilot</h3>
    <p style={{ marginTop: 0 }}>{a.activated ? "Activated: uploaded data, has an approved model and a dashboard, and has asked a question." : "Not activated yet."}{" "}
      {Object.entries(a.activation_steps).map(([k, v]) => <span key={k} style={{ marginRight: 8 }}>{v ? "✓" : "○"} {k.replace(/_/g, " ")}</span>)}</p>
    <p>Time from sign-up to first upload: {mins(a.minutes_to_first_upload)}; first dashboard: {mins(a.minutes_to_first_dashboard)}; first answer: {mins(a.minutes_to_first_answer)}.</p>
    <p>Active people: {a.active_people_7d} in the last 7 days, {a.active_people_30d} in the last 30. Weekly: {a.weekly_active_people.map((w: any) => w.active_people).join(" · ")}</p>
    <p style={{ marginBottom: 0 }}>Last 30 days: {a.cost_to_serve_30d.questions} questions, {Number(a.cost_to_serve_30d.rows_loaded).toLocaleString()} rows loaded. AI tokens this month: {Number(a.cost_to_serve_30d.ai_tokens_this_month).toLocaleString()}.</p></div>);
}

function Settings() {
  const [f, setF] = useState({ name: "", currency: "", timezone: "", auto_model: true, require_mfa: false, business_description: "" });
  const [role, setRole] = useState("");
  const [msg, setMsg] = useState("");
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let live = true;
    api("/settings").then(r => { if (!live) return; setF({ name: r.name, currency: r.currency, timezone: r.timezone, auto_model: r.auto_model, require_mfa: r.require_mfa, business_description: r.business_description || "" }); setRole(r.your_role); setLoaded(true); })
      .catch(e => live && setMsg(e.message));
    return () => { live = false; };
  }, []);
  const save = async () => { try { await api("/settings", { method: "PATCH", body: JSON.stringify(f) }); setMsg("Saved."); window.dispatchEvent(new Event("settings-saved")); } catch (e: any) { setMsg(e.message); } };
  return (<><div style={card}>
    <p style={{ marginTop: 0 }}>Your role: <b>{role}</b>. Only administrators can change settings.</p>
    <label>Organisation<input disabled={!loaded} value={f.name} onChange={e => setF(v => ({ ...v, name: e.target.value }))} /></label>
    <label>What does your business do? (up to 500 characters)<textarea rows={2} maxLength={500} disabled={!loaded} value={f.business_description} onChange={e => setF(v => ({ ...v, business_description: e.target.value }))} /></label>
    <label>Currency (3 letters, e.g. GBP)<input disabled={!loaded} value={f.currency} onChange={e => setF(v => ({ ...v, currency: e.target.value.toUpperCase() }))} /></label>
    <label>Time zone (e.g. Europe/London)<input disabled={!loaded} value={f.timezone} onChange={e => setF(v => ({ ...v, timezone: e.target.value }))} /></label>
    <label style={{ display: "block", margin: "8px 0" }}><input type="checkbox" disabled={!loaded} checked={f.auto_model}
      onChange={e => setF(v => ({ ...v, auto_model: e.target.checked }))} style={{ display: "inline", width: "auto", marginRight: 6 }} />
      Build models and approve standard metrics automatically when uploaded columns are recognised</label>
    <p style={{ margin: "0 0 8px", fontSize: 13 }}>Anything unclear is still left for a person to confirm, and every automatic step is recorded in the Activity log. Turn this off if every model and metric must be approved by hand.</p>
    <label style={{ display: "block", margin: "8px 0" }}><input type="checkbox" disabled={!loaded || role !== "admin"} checked={f.require_mfa}
      onChange={e => setF(v => ({ ...v, require_mfa: e.target.checked }))} style={{ display: "inline", width: "auto", marginRight: 6 }} />
      Require two-step sign-in for everyone in this organisation</label>
    <p style={{ margin: "0 0 8px", fontSize: 13 }}>People who have not set it up can only reach the set-up screen until they do. You must have it on for your own account first. People who sign in through a company identity provider use that provider's own checks.</p>
    <button onClick={save} disabled={!loaded || role !== "admin"}>Save settings</button> {msg && <span role="status">{msg}</span>}
  </div>{role === "admin" && <><QualityRules /><CustomRules /></>}{role === "admin" && <Classification />}{role === "admin" && <ProductAnalytics />}{role === "admin" && <YourData />}</>);
}

function WorkspaceOverview({ onPick }: { onPick: (id: string) => void }) {
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { api("/workspaces/overview").then(setRows).catch(() => setRows([])); }, []);
  if (!rows) return <p>Loading…</p>;
  return (<table data-testid="workspace-overview"><thead><tr><th>Workspace</th><th>Your role</th><th>Latest weekly summary</th><th>Alerts triggered</th><th>Sources</th><th></th></tr></thead><tbody>
    {rows.map(r => <tr key={r.id}><td>{r.name}{r.current ? " (open)" : ""}</td><td>{r.role}</td><td>{r.summary ? `${r.summary.headline} (${r.summary.period_start} to ${r.summary.period_end})` : "None yet"}</td>
      <td>{r.alerts_triggered}</td><td>{r.data_sources}</td><td>{!r.current && <button onClick={() => onPick(r.id)}>Open</button>}</td></tr>)}</tbody></table>);
}

function WorkspaceSwitcher({ onSwitched }: { onSwitched: () => void }) {
  const [ws, setWs] = useState<any[]>([]);
  const [showAll, setShowAll] = useState(false);
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState("");
  const load = useCallback(() => api("/workspaces").then(setWs).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  const go = async (r: Promise<any>) => { try { const x = await r; setToken(x.token); setAdding(false); setName(""); setErr(""); onSwitched(); await load(); } catch (e: any) { setErr(e.message); } };
  const cur = ws.find(w => w.current);
  return (<div style={{ float: "right" }} data-testid="workspace-switcher">
    <select aria-label="Workspace" value={cur?.id || ""} onChange={e => go(api("/workspaces/switch", { method: "POST", body: JSON.stringify({ tenant_id: e.target.value }) }))}>
      {ws.map(w => <option key={w.id} value={w.id}>{w.name} ({w.role})</option>)}</select>{" "}
    {adding
      ? <><input aria-label="New workspace name" placeholder="Workspace name" value={name} onChange={e => setName(e.target.value)} style={{ display: "inline", width: 160 }} />{" "}
          <button disabled={!name.trim()} onClick={() => go(api("/workspaces", { method: "POST", body: JSON.stringify({ name }) }))}>Create</button>{" "}
          <button onClick={() => setAdding(false)} style={{ background: "#6b7280" }}>Cancel</button></>
      : <><button onClick={() => setAdding(true)} style={{ background: "#6b7280" }}>New workspace</button>{" "}
          {ws.length > 1 && <button onClick={() => setShowAll(!showAll)} style={{ background: "#6b7280" }}>{showAll ? "Hide overview" : "All workspaces"}</button>}</>}
    {showAll && <div style={{ ...card, clear: "both", background: "#fff", position: "relative", zIndex: 5 }}><WorkspaceOverview onPick={id => { setShowAll(false); go(api("/workspaces/switch", { method: "POST", body: JSON.stringify({ tenant_id: id }) })); }} /></div>}
    {err && <span role="alert" style={{ color: "#b00020", marginLeft: 8 }}>{err}</span>}
  </div>);
}

export default function Page() {
  const [authed, setAuthed] = useState(false);
  const [tab, setTab] = useState<Tab>("home");
  const [enrol, setEnrol] = useState(false);            // organisation requires two-step and this person has not set it up
  const [enrolMe, setEnrolMe] = useState<any>(null);
  const [epoch, setEpoch] = useState(0);                // bumps when the workspace changes: every page reloads its data
  useEffect(() => {
    if (!authed) return;
    api("/auth/me").then(r => setEnrol(!!r.mfa_enrollment_needed)).catch(() => {});
    const on = () => setEnrol(true);
    window.addEventListener("mfa-needed", on);
    return () => window.removeEventListener("mfa-needed", on);
  }, [authed]);
  if (!authed) return <Auth onAuthed={() => setAuthed(true)} />;
  if (enrol) return (
    <main style={{ maxWidth: 900, margin: "0 auto", padding: 24 }} data-testid="mfa-enrol">
      <div style={card}>
        <h2 style={{ marginTop: 0 }}>Set up two-step sign-in to continue</h2>
        <p>Your organisation requires two-step sign-in. Add DataPilot to an authenticator app, enter the code, and save your recovery codes.</p>
      </div>
      <AccountSecurity onLoaded={setEnrolMe} />
      {enrolMe?.mfa_enabled && <button onClick={() => setEnrol(false)}>I have saved my recovery codes - continue</button>}
    </main>);
  return (
    <main style={{ maxWidth: 900, margin: "0 auto", padding: 24 }}>
      <WorkspaceSwitcher onSwitched={() => { setTab("home"); setEpoch(e => e + 1); }} />
      <nav style={{ marginBottom: 16 }}>
        {(["home", "dashboards", "sources", "metrics", "ask", "reports", "alerts", "activity", "settings"] as Tab[]).map(t => <button key={t} onClick={() => setTab(t)} disabled={tab === t} style={{ marginRight: 8 }}>{{ home: "Home", dashboards: "Dashboards", sources: "Data Sources", metrics: "Business Metrics", ask: "Ask Your Data", reports: "Reports", alerts: "Alerts", activity: "Activity", settings: "Settings" }[t]}</button>)}
      </nav>
      <ConsentBanner key={`c${epoch}`} />
      <div key={epoch}>
      {tab === "home" ? <Home /> : tab === "dashboards" ? <Dashboards /> : tab === "sources" ? <Sources /> : tab === "metrics" ? <Metrics /> : tab === "reports" ? <Reports /> : tab === "alerts" ? <Alerts /> : tab === "activity" ? <Activity /> : tab === "settings" ? <><Settings /><Notifications /><AccountSecurity /><Users /></> : <Ask />}
      </div>
    </main>
  );
}
