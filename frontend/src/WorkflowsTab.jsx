import { useCallback, useEffect, useState } from "react"
import { api } from "./api"
import { Btn, Chip, StatusChip } from "./ui"
import { fmtInterval, fmtTime, inputStyle } from "./format"

const INTERVALS = [["", "manual only"], ["15", "every 15 min"], ["60", "every hour"], ["360", "every 6 hours"], ["1440", "daily"]]

// Used for "save this run as a workflow" (from a run) and "new workflow" (from scratch).
export function WorkflowForm({ runId, onSaved, onCancel }) {
  const [name, setName] = useState("")
  const [instruction, setInstruction] = useState("")
  const [interval, setIntervalValue] = useState("")
  const [alertBelow, setAlertBelow] = useState("")
  const [profile, setProfile] = useState("")
  const [profiles, setProfiles] = useState([])
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  useEffect(() => { api("/api/profiles").then(setProfiles).catch(() => {}) }, [])

  const save = async () => {
    setBusy(true); setError("")
    const body = {
      name: name.trim(),
      interval_minutes: interval ? Number(interval) : null,
      alert_below: alertBelow !== "" ? Number(alertBelow) : null,
      profile: profile || null,
    }
    try {
      if (runId) await api(`/api/workflows/from-run/${runId}`, { method: "POST", body })
      else await api("/api/workflows", { method: "POST", body: { ...body, instruction: instruction.trim() } })
      onSaved?.()
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  const valid = name.trim() && (runId || instruction.trim().length >= 3)
  return (
    <div style={{ background: "#faf5ff", border: "1px solid #e9d5ff", borderRadius: 10, padding: 10, display: "grid", gap: 7 }}>
      <input style={inputStyle} placeholder="workflow name (e.g. Indore → Bhopal bus fare)" value={name} onChange={(e) => setName(e.target.value)} />
      {!runId && <textarea style={{ ...inputStyle, resize: "none" }} rows={2} placeholder="task for the agent…" value={instruction} onChange={(e) => setInstruction(e.target.value)} />}
      <div style={{ display: "flex", gap: 7 }}>
        <select style={inputStyle} value={interval} onChange={(e) => setIntervalValue(e.target.value)} aria-label="Schedule">
          {INTERVALS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <input style={inputStyle} type="number" min="0" placeholder="alert if price below…" value={alertBelow} onChange={(e) => setAlertBelow(e.target.value)} aria-label="Alert below" />
      </div>
      {profiles.length > 0 && (
        <select style={inputStyle} value={profile} onChange={(e) => setProfile(e.target.value)} aria-label="Run signed in as">
          <option value="">run without a saved login</option>
          {profiles.map((p) => <option key={p.name} value={p.name}>run signed in as: {p.name}</option>)}
        </select>
      )}
      {error && <div style={{ fontSize: 10, color: "#dc2626" }}>{error}</div>}
      <div style={{ display: "flex", gap: 7, justifyContent: "flex-end" }}>
        {onCancel && <Btn small onClick={onCancel}>cancel</Btn>}
        <Btn small variant="primary" disabled={!valid || busy} onClick={save}>save workflow</Btn>
      </div>
    </div>
  )
}

export default function WorkflowsTab() {
  const [items, setItems] = useState(null)
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState("")

  const load = useCallback(() => api("/api/workflows").then(setItems).catch((e) => setError(e.message)), [])
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t) }, [load])

  const act = (fn) => async () => { try { setError(""); await fn(); load() } catch (e) { setError(e.message) } }

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ fontSize: 10, color: "#64748b", lineHeight: 1.6 }}>
        Saved tasks run on a schedule in a hidden browser. Risky steps (payments) are never done unattended. Set an alert level to get notified when a price drops below it.
      </div>
      {adding
        ? <WorkflowForm onSaved={() => { setAdding(false); load() }} onCancel={() => setAdding(false)} />
        : <Btn variant="primary" onClick={() => setAdding(true)} style={{ justifySelf: "start" }}>+ new workflow</Btn>}
      {error && <div style={{ fontSize: 10, color: "#dc2626" }}>{error}</div>}
      {items === null && <div style={{ fontSize: 11, color: "#94a3b8" }}>loading…</div>}
      {items?.length === 0 && <div style={{ fontSize: 11, color: "#94a3b8" }}>No workflows yet. Finish a task, then use “save as workflow”.</div>}
      {items?.map((w) => (
        <div key={w.id} style={{ border: "1px solid #e2e8f0", borderRadius: 10, padding: 10, background: w.enabled ? "#fff" : "#f8fafc", opacity: w.enabled ? 1 : 0.7 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <b style={{ fontSize: 12, color: "#0f172a" }}>{w.name}</b>
            <Chip>{fmtInterval(w.interval_minutes)}</Chip>
            {w.alert_below != null && <Chip color="#b45309" bg="#fef3c7">alert &lt; {w.alert_below}</Chip>}
            {w.profile && <Chip color="#0369a1" bg="#e0f2fe">🔐 {w.profile}</Chip>}
            {w.last_status && <StatusChip status={w.last_status} />}
          </div>
          <div style={{ fontSize: 10, color: "#64748b", margin: "5px 0" }}>{w.instruction}</div>
          <div style={{ fontSize: 10, color: "#94a3b8" }}>
            last run {fmtTime(w.last_run_at)}{w.last_value != null ? ` · lowest price ${w.last_value}` : ""}{w.next_run_at && w.enabled ? ` · next ${fmtTime(w.next_run_at)}` : ""}
          </div>
          {w.last_result && <div style={{ fontSize: 10, color: "#475569", marginTop: 4 }}>{w.last_result}</div>}
          <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
            <Btn small onClick={act(() => api(`/api/workflows/${w.id}/run`, { method: "POST" }))}>▶ run now</Btn>
            <Btn small onClick={act(() => api(`/api/workflows/${w.id}`, { method: "PATCH", body: { enabled: !w.enabled } }))}>{w.enabled ? "pause" : "enable"}</Btn>
            <Btn small variant="danger" onClick={act(() => api(`/api/workflows/${w.id}`, { method: "DELETE" }))}>delete</Btn>
          </div>
        </div>
      ))}
    </div>
  )
}

