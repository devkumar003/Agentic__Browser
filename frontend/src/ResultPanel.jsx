import { useState } from "react"
import { assetUrl } from "./api"
import { WorkflowForm } from "./WorkflowsTab"
import { Btn } from "./ui"
import { MONO } from "./format"

const TONES = {
  done:    { border: "#6ee7b7", bg: "#f0fdf4", fg: "#064e3b", label: "Result" },
  blocked: { border: "#fcd34d", bg: "#fffbeb", fg: "#78350f", label: "Needs you" },
  stopped: { border: "#cbd5e1", bg: "#f8fafc", fg: "#334155", label: "Stopped" },
}

function cell(v) {
  if (v === null || v === undefined) return ""
  if (typeof v === "object") return JSON.stringify(v)
  return String(v)
}

// The agent's answer, plus a table of any structured data with CSV/Excel download.
export default function ResultPanel({ result }) {
  const [collapsed, setCollapsed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  if (!result || (!result.text && !result.data?.length)) return null

  const tone = TONES[result.status] || TONES.done
  const rows = Array.isArray(result.data) ? result.data.slice(0, 100) : []
  const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))].slice(0, 8)

  return (
    <div style={{
      position: "absolute", left: 12, right: 12, bottom: 12, maxHeight: collapsed ? 40 : "48%", overflow: "auto",
      background: "rgba(255,255,255,0.97)", border: `1px solid ${tone.border}`, borderRadius: 10, padding: "8px 12px",
      boxShadow: "0 4px 14px #0000001f", fontFamily: MONO, color: tone.fg, fontSize: 12, cursor: "default",
    }} onClick={(e) => e.stopPropagation()}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <b style={{ flex: 1, whiteSpace: "nowrap" }}>{tone.label}{rows.length ? ` · ${result.data.length} rows` : ""}</b>
        {result.runId && !collapsed && (
          <>
            {rows.length > 0 && <Btn small href={assetUrl(`/api/runs/${result.runId}/export?fmt=csv`)} download>⬇ CSV</Btn>}
            {rows.length > 0 && <Btn small href={assetUrl(`/api/runs/${result.runId}/export?fmt=xlsx`)} download>⬇ Excel</Btn>}
            {result.status === "done" && <Btn small onClick={() => setSaving((s) => !s)}>★ save as workflow</Btn>}
          </>
        )}
        <Btn small onClick={() => setCollapsed((c) => !c)} title={collapsed ? "Expand" : "Collapse"}>{collapsed ? "▴" : "▾"}</Btn>
      </div>
      {!collapsed && (
        <>
          {result.text && <div style={{ marginTop: 6, whiteSpace: "pre-wrap", userSelect: "text" }}>{result.text}</div>}
          {rows.length > 0 && (
            <div style={{ overflow: "auto", marginTop: 8, border: "1px solid #e2e8f0", borderRadius: 8 }}>
              <table style={{ borderCollapse: "collapse", width: "100%", fontSize: 11, color: "#0f172a" }}>
                <thead>
                  <tr>{cols.map((c) => <th key={c} style={{ textAlign: "left", padding: "4px 8px", background: "#f1f5f9", borderBottom: "1px solid #e2e8f0" }}>{c}</th>)}</tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i}>{cols.map((c) => <td key={c} style={{ padding: "4px 8px", borderBottom: "1px solid #f1f5f9", maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={cell(r[c])}>{cell(r[c])}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {saving && !saved && <div style={{ marginTop: 8 }}><WorkflowForm runId={result.runId} onSaved={() => { setSaved(true); setSaving(false) }} onCancel={() => setSaving(false)} /></div>}
          {saved && <div style={{ marginTop: 6, fontSize: 10, color: "#15803d" }}>✓ saved — see the Workflows tab</div>}
        </>
      )}
    </div>
  )
}
