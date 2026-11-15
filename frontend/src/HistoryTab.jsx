import { useCallback, useEffect, useRef, useState } from "react"
import { api, assetUrl } from "./api"
import { WorkflowForm } from "./WorkflowsTab"
import { Btn, Chip, StatusChip } from "./ui"
import { fmtMoney, fmtTime } from "./format"

function stepLabel(a) {
  const target = a.url ?? a.text ?? a.selector ?? a.key ?? (a.id != null ? `#${a.id}` : "") ?? ""
  return `${a.action}${target ? " · " + String(target).slice(0, 48) : ""}`
}

function Replay({ runId, onBack, onRerun }) {
  const [run, setRun] = useState(null)
  const [i, setI] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const timer = useRef(null)

  useEffect(() => { api(`/api/runs/${runId}`).then(setRun).catch((e) => setError(e.message)) }, [runId])

  useEffect(() => {
    if (!playing || !run) return undefined
    timer.current = setInterval(() => setI((n) => (n + 1 >= run.steps.length ? (setPlaying(false), n) : n + 1)), 1300)
    return () => clearInterval(timer.current)
  }, [playing, run])

  if (error) return <div style={{ fontSize: 11, color: "#dc2626" }}>{error}</div>
  if (!run) return <div style={{ fontSize: 11, color: "#94a3b8" }}>loading…</div>

  // show the latest screenshot at or before the selected step
  let shotIdx = -1
  for (let k = Math.min(i, run.steps.length - 1); k >= 0; k--) if (run.steps[k].has_screenshot) { shotIdx = run.steps[k].idx; break }

  const remove = async () => { await api(`/api/runs/${runId}`, { method: "DELETE" }); onBack(true) }

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <Btn small onClick={() => onBack(false)} style={{ justifySelf: "start" }}>← back</Btn>
      <div style={{ fontSize: 12, fontWeight: 700, color: "#0f172a" }}>{run.instruction}</div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
        <StatusChip status={run.status} />
        <Chip>{fmtTime(run.created_at)}</Chip>
        <Chip>{run.steps_count} steps</Chip>
        {(run.prompt_tokens + run.completion_tokens) > 0 && <Chip>{(run.prompt_tokens + run.completion_tokens).toLocaleString()} tokens · ~{fmtMoney(run.cost)}</Chip>}
      </div>
      {run.result && <div style={{ fontSize: 11, color: "#064e3b", background: "#f0fdf4", border: "1px solid #bbf7d0", borderRadius: 8, padding: "7px 10px", whiteSpace: "pre-wrap" }}>{run.result}</div>}

      {run.steps.length > 0 && (
        <>
          <div style={{ border: "1px solid #e2e8f0", borderRadius: 8, overflow: "hidden", background: "#f1f5f9", minHeight: 80 }}>
            {shotIdx >= 0
              ? <img alt={`Step ${i + 1}`} src={assetUrl(`/api/runs/${runId}/screens/${shotIdx}.png`)} style={{ width: "100%", display: "block" }} />
              : <div style={{ padding: 20, fontSize: 10, color: "#94a3b8", textAlign: "center" }}>no screenshot for this step</div>}
          </div>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <Btn small onClick={() => { if (!playing && i >= run.steps.length - 1) setI(0); setPlaying((p) => !p) }}>{playing ? "⏸ pause" : "▶ replay"}</Btn>
            <input type="range" aria-label="Step" min={0} max={run.steps.length - 1} value={i} onChange={(e) => { setPlaying(false); setI(Number(e.target.value)) }} style={{ flex: 1 }} />
            <span style={{ fontSize: 10, color: "#64748b" }}>{i + 1}/{run.steps.length}</span>
          </div>
          <div style={{ maxHeight: 150, overflow: "auto", border: "1px solid #e2e8f0", borderRadius: 8 }}>
            {run.steps.map((s, k) => (
              <div key={s.idx} onClick={() => { setPlaying(false); setI(k) }} style={{
                fontSize: 10, padding: "4px 9px", cursor: "pointer",
                background: k === i ? "#ede9fe" : "transparent", color: s.action.error ? "#dc2626" : "#475569",
              }}>
                {k + 1}. {stepLabel(s.action)}{s.action.error ? " — failed" : ""}
              </div>
            ))}
          </div>
        </>
      )}

      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <Btn small variant="primary" onClick={() => onRerun(run.instruction)}>↻ re-run</Btn>
        <Btn small onClick={() => setSaving((s) => !s)}>★ save as workflow</Btn>
        <Btn small href={assetUrl(`/api/runs/${runId}/export?fmt=csv`)} download>⬇ CSV</Btn>
        <Btn small href={assetUrl(`/api/runs/${runId}/export?fmt=xlsx`)} download>⬇ Excel</Btn>
        <Btn small variant="danger" onClick={remove}>delete</Btn>
      </div>
      {saving && <WorkflowForm runId={runId} onSaved={() => setSaving(false)} onCancel={() => setSaving(false)} />}
    </div>
  )
}

export default function HistoryTab({ onRerun }) {
  const [runs, setRuns] = useState(null)
  const [open, setOpen] = useState(null)
  const [error, setError] = useState("")
  const load = useCallback(() => api("/api/runs").then(setRuns).catch((e) => setError(e.message)), [])
  useEffect(() => { load() }, [load])

  if (open) return <Replay runId={open} onBack={(changed) => { setOpen(null); if (changed) load() }} onRerun={onRerun} />
  return (
    <div style={{ display: "grid", gap: 8 }}>
      {error && <div style={{ fontSize: 10, color: "#dc2626" }}>{error}</div>}
      {runs === null && <div style={{ fontSize: 11, color: "#94a3b8" }}>loading…</div>}
      {runs?.length === 0 && <div style={{ fontSize: 11, color: "#94a3b8" }}>No runs yet. Finished tasks appear here with screenshots you can replay.</div>}
      {runs?.map((r) => (
        <button key={r.id} type="button" onClick={() => setOpen(r.id)} style={{
          textAlign: "left", border: "1px solid #e2e8f0", borderRadius: 10, padding: "8px 10px", background: "#fff", cursor: "pointer", fontFamily: "inherit",
        }}>
          <div style={{ fontSize: 11, color: "#0f172a", fontWeight: 700, marginBottom: 4 }}>{r.instruction.slice(0, 90)}</div>
          <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
            <StatusChip status={r.status} />
            <span style={{ fontSize: 10, color: "#94a3b8" }}>{fmtTime(r.created_at)} · {r.steps_count} steps{r.source !== "manual" ? " · scheduled" : ""}</span>
          </div>
        </button>
      ))}
    </div>
  )
}
