import { useCallback, useEffect, useState } from "react"
import { api } from "./api"
import HistoryTab from "./HistoryTab"
import WorkflowsTab from "./WorkflowsTab"
import { Btn } from "./ui"
import { MONO, fmtTime, inputStyle } from "./format"

function MemoryTab() {
  const [notes, setNotes] = useState(null)
  const [text, setText] = useState("")
  const [error, setError] = useState("")
  const load = useCallback(() => api("/api/notes").then(setNotes).catch((e) => setError(e.message)), [])
  useEffect(() => { load() }, [load])

  const add = async () => {
    if (!text.trim()) return
    try { await api("/api/notes", { method: "POST", body: { text: text.trim() } }); setText(""); load() } catch (e) { setError(e.message) }
  }
  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ fontSize: 10, color: "#64748b", lineHeight: 1.6 }}>
        Things the agent should always know, like your city, budget or usual seat. They are added to every task. It also sees your last few finished tasks.
      </div>
      <div style={{ display: "flex", gap: 6 }}>
        <input style={inputStyle} value={text} placeholder="e.g. I live in Indore; prefer window seats" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && add()} aria-label="New memory note" maxLength={500} />
        <Btn variant="primary" onClick={add} disabled={!text.trim()}>add</Btn>
      </div>
      {error && <div style={{ fontSize: 10, color: "#dc2626" }}>{error}</div>}
      {notes?.length === 0 && <div style={{ fontSize: 11, color: "#94a3b8" }}>Nothing saved yet.</div>}
      {notes?.map((n) => (
        <div key={n.id} style={{ display: "flex", gap: 8, alignItems: "center", border: "1px solid #e2e8f0", borderRadius: 8, padding: "6px 10px", background: "#fff" }}>
          <span style={{ flex: 1, fontSize: 11, color: "#0f172a" }}>{n.text}</span>
          <Btn small variant="danger" onClick={async () => { await api(`/api/notes/${n.id}`, { method: "DELETE" }); load() }}>✕</Btn>
        </div>
      ))}
    </div>
  )
}

function LoginsTab({ encrypted, onChanged }) {
  const [items, setItems] = useState(null)
  const [error, setError] = useState("")
  const load = useCallback(() => api("/api/profiles").then(setItems).catch((e) => setError(e.message)), [])
  useEffect(() => { load() }, [load])

  const remove = async (name) => {
    if (!window.confirm(`Forget the saved login “${name}”? You will need to sign in again.`)) return
    try { await api(`/api/profiles/${encodeURIComponent(name)}`, { method: "DELETE" }); load(); onChanged?.() } catch (e) { setError(e.message) }
  }
  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ fontSize: 10, color: "#64748b", lineHeight: 1.7 }}>
        A saved login keeps you signed in to sites. To add one, choose <b>+ New login</b> in the task panel, sign in on the site, and it is remembered automatically.
        {" "}{encrypted ? "🔒 Stored encrypted on the server." : "⚠ Stored on the server without encryption. Set PROFILE_ENCRYPTION_KEY and an access token to protect them."}
      </div>
      {error && <div style={{ fontSize: 10, color: "#dc2626" }}>{error}</div>}
      {items?.length === 0 && <div style={{ fontSize: 11, color: "#94a3b8" }}>No saved logins yet.</div>}
      {items?.map((p) => (
        <div key={p.name} style={{ border: "1px solid #e2e8f0", borderRadius: 10, padding: "9px 11px", background: "#fff", display: "flex", gap: 10, alignItems: "center" }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: "#0f172a" }}>🔐 {p.name}</div>
            <div style={{ fontSize: 10, color: "#64748b", marginTop: 3, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {p.locked ? "locked (encryption key missing)" : p.domains.length ? p.domains.join(", ") : "no cookies yet"}
            </div>
            <div style={{ fontSize: 9, color: "#94a3b8", marginTop: 2 }}>saved {fmtTime(p.saved_at)}</div>
          </div>
          <Btn small variant="danger" onClick={() => remove(p.name)}>forget</Btn>
        </div>
      ))}
    </div>
  )
}

function AlertsTab({ onChanged }) {
  const [alerts, setAlerts] = useState(null)
  const load = useCallback(() => api("/api/alerts").then(setAlerts).catch(() => setAlerts([])), [])
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t) }, [load])
  return (
    <div style={{ display: "grid", gap: 8 }}>
      {alerts?.length === 0 && <div style={{ fontSize: 11, color: "#94a3b8" }}>No price alerts yet. Add an alert level to a workflow.</div>}
      {alerts?.map((a) => (
        <div key={a.id} style={{ border: `1px solid ${a.seen ? "#e2e8f0" : "#fcd34d"}`, background: a.seen ? "#fff" : "#fffbeb", borderRadius: 10, padding: "8px 10px" }}>
          <div style={{ fontSize: 11, color: "#0f172a" }}>🔔 {a.message}</div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 6 }}>
            <span style={{ fontSize: 10, color: "#94a3b8" }}>{fmtTime(a.created_at)}</span>
            {!a.seen && <Btn small onClick={async () => { await api(`/api/alerts/${a.id}/seen`, { method: "POST" }); load(); onChanged?.() }}>mark seen</Btn>}
          </div>
        </div>
      ))}
    </div>
  )
}

const TABS = [["history", "History"], ["workflows", "Workflows"], ["memory", "Memory"], ["logins", "Logins"], ["alerts", "Alerts"]]

export default function Library({ tab, setTab, onClose, onRerun, unreadAlerts, onAlertsChanged, encrypted, onProfilesChanged, compact }) {
  return (
    <aside aria-label="Library" style={{
      position: "absolute", top: 0, right: 0, bottom: 0, width: compact ? "100%" : 440, maxWidth: "100%", zIndex: 30,
      background: "#f8fafc", borderLeft: "1px solid #e2e8f0", boxShadow: "-8px 0 24px #0000001a",
      display: "flex", flexDirection: "column", fontFamily: MONO,
    }}>
      <div style={{ display: "flex", alignItems: "center", padding: "10px 14px", gap: 6, borderBottom: "1px solid #e2e8f0", background: "#fff", overflowX: "auto" }}>
        {TABS.map(([id, label]) => (
          <button key={id} type="button" onClick={() => setTab(id)} style={{ whiteSpace: "nowrap",
            border: "none", background: tab === id ? "#ede9fe" : "transparent", color: tab === id ? "#7c3aed" : "#64748b",
            fontWeight: 700, fontSize: 11, padding: "5px 10px", borderRadius: 8, cursor: "pointer", fontFamily: MONO,
          }}>
            {label}{id === "alerts" && unreadAlerts > 0 ? ` (${unreadAlerts})` : ""}
          </button>
        ))}
        <div style={{ flex: 1 }} />
        <Btn small onClick={onClose} title="Close">✕</Btn>
      </div>
      <div style={{ flex: 1, overflow: "auto", padding: 14 }}>
        {tab === "history" && <HistoryTab onRerun={onRerun} />}
        {tab === "workflows" && <WorkflowsTab />}
        {tab === "memory" && <MemoryTab />}
        {tab === "logins" && <LoginsTab encrypted={encrypted} onChanged={onProfilesChanged} />}
        {tab === "alerts" && <AlertsTab onChanged={onAlertsChanged} />}
      </div>
    </aside>
  )
}
