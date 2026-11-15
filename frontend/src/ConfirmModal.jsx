import { Btn } from "./ui"
import { MONO } from "./format"

function describe(action) {
  const bits = [action.action]
  if (action.id != null) bits.push(`element #${action.id}`)
  if (action.selector) bits.push(action.selector)
  if (action.text) bits.push(`text="${action.text}"`)
  if (action.url) bits.push(action.url)
  return bits.join(" · ")
}

// Shown when the agent wants to do something risky (pay, buy, enter card/password…).
export default function ConfirmModal({ request, onAnswer }) {
  if (!request) return null
  return (
    <div role="dialog" aria-modal="true" aria-label="Approve action" style={{
      position: "fixed", inset: 0, background: "#0f172a88", display: "grid", placeItems: "center", zIndex: 50, fontFamily: MONO,
    }}>
      <div style={{ width: 460, maxWidth: "92vw", background: "#fff", borderRadius: 14, border: "2px solid #fcd34d", boxShadow: "0 20px 50px #0000004d", overflow: "hidden" }}>
        <div style={{ background: "#fef3c7", padding: "12px 16px", color: "#92400e", fontWeight: 700, fontSize: 13 }}>
          ⚠ Approve this action?
        </div>
        <div style={{ padding: 16 }}>
          <div style={{ fontSize: 12, color: "#0f172a", lineHeight: 1.6 }}>{request.reason}</div>
          <div style={{ marginTop: 8, fontSize: 10, color: "#64748b", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8, padding: "6px 9px", wordBreak: "break-all" }}>
            {describe(request.action || {})}
          </div>
          {request.screenshot && (
            <img alt="Page before the action" src={`data:image/png;base64,${request.screenshot}`}
              style={{ width: "100%", marginTop: 12, borderRadius: 8, border: "1px solid #e2e8f0" }} />
          )}
          <div style={{ display: "flex", gap: 10, justifyContent: "flex-end", marginTop: 16 }}>
            <Btn variant="danger" onClick={() => onAnswer(false)}>✕ deny</Btn>
            <Btn variant="good" onClick={() => onAnswer(true)}>✓ approve</Btn>
          </div>
          <div style={{ fontSize: 9, color: "#94a3b8", marginTop: 10 }}>The agent waits for you. No answer within 5 minutes counts as deny.</div>
        </div>
      </div>
    </div>
  )
}
