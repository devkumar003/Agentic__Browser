import { useEffect, useRef, useState } from "react"
import ResultPanel from "./ResultPanel"
import { Btn } from "./ui"

const SPECIAL_KEYS = [
  "Enter", "Backspace", "Delete", "Tab", "Escape",
  "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
  "PageUp", "PageDown", "Home", "End",
]

function NavButton({ label, title, onClick, disabled }) {
  return (
    <button type="button" title={title} aria-label={title} onClick={onClick} disabled={disabled} style={{
      border: "none", background: "transparent", fontSize: 14, width: 26, height: 26, borderRadius: 6,
      color: disabled ? "#cbd5e1" : "#475569", cursor: disabled ? "not-allowed" : "pointer",
    }}>{label}</button>
  )
}

export default function BrowserHero({
  screenSrc, currentUrl, isRunning, steps, maxSteps = 20, profile, compact,
  sendMessage, interactive, result, tabs = [],
  paused, pausing, handoff, statusLine, onResume,
}) {
  const boxRef = useRef(null)
  const imgRef = useRef(null)
  const wheelAcc = useRef(0)
  const wheelTimer = useRef(null)
  const [draft, setDraft] = useState("")
  const [editing, setEditing] = useState(false)

  useEffect(() => { if (!editing) setDraft(currentUrl || "") }, [currentUrl, editing])

  // Convert a mouse event on the <img> into 0..1 page coordinates,
  // accounting for the letterboxing added by object-fit: contain.
  const toFractions = (e) => {
    const img = imgRef.current
    if (!img || !img.naturalWidth) return null
    const r = img.getBoundingClientRect()
    const scale = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight)
    const w = img.naturalWidth * scale
    const h = img.naturalHeight * scale
    const x = (e.clientX - r.left - (r.width - w) / 2) / w
    const y = (e.clientY - r.top - (r.height - h) / 2) / h
    if (x < 0 || x > 1 || y < 0 || y > 1) return null
    return { x, y }
  }

  const handleClick = (e) => {
    if (!interactive) return
    boxRef.current?.focus()
    const p = toFractions(e)
    if (p) sendMessage({ type: "mouse_click", x: p.x, y: p.y })
  }

  const handleKeyDown = (e) => {
    if (!interactive || e.ctrlKey || e.metaKey || e.altKey) return
    if (e.key.length === 1) {
      e.preventDefault()
      sendMessage({ type: "type_text", text: e.key })
    } else if (SPECIAL_KEYS.includes(e.key)) {
      e.preventDefault()
      sendMessage({ type: "key_press", key: e.key })
    }
  }

  // Wheel needs a non-passive native listener so the outer page does not scroll.
  // Deltas are batched so we do not flood the WebSocket.
  useEffect(() => {
    const el = boxRef.current
    if (!el || !interactive) return undefined
    const onWheel = (e) => {
      e.preventDefault()
      wheelAcc.current += e.deltaY
      if (wheelTimer.current) return
      wheelTimer.current = setTimeout(() => {
        sendMessage({ type: "mouse_wheel", dy: wheelAcc.current })
        wheelAcc.current = 0
        wheelTimer.current = null
      }, 100)
    }
    el.addEventListener("wheel", onWheel, { passive: false })
    return () => {
      el.removeEventListener("wheel", onWheel)
      clearTimeout(wheelTimer.current)
      wheelTimer.current = null
      wheelAcc.current = 0
    }
  }, [interactive, sendMessage])

  const submitUrl = (e) => {
    e.preventDefault()
    if (interactive && draft.trim()) sendMessage({ type: "navigate_url", url: draft.trim() })
    setEditing(false)
  }

  const badge = isRunning && !paused ? (pausing ? "PAUSING…" : "AGENT WORKING · PAUSE TO TAKE OVER")
    : interactive ? (compact ? "YOU CONTROL" : "YOU CONTROL · CLICK / SCROLL / TYPE") : "NOT CONNECTED"

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", minWidth: 0, background: "#f1f5f9", position: "relative" }}>

      {/* Progress bar */}
      <div style={{ height: 3, background: "#e2e8f0", overflow: "hidden", position: "relative", flexShrink: 0 }}>
        {isRunning && !paused && (
          <div className="anim-sweep" style={{
            position: "absolute", top: 0, height: "100%", width: "40%",
            background: "linear-gradient(90deg,transparent,#7c3aed,#a78bfa,transparent)",
            boxShadow: "0 0 12px #7c3aed66",
          }} />
        )}
      </div>

      {/* Tab strip */}
      {tabs.length > 0 && (
        <div role="tablist" aria-label="Browser tabs" style={{
          display: "flex", alignItems: "flex-end", gap: 4, padding: "6px 10px 0", background: "#e2e8f0",
          overflowX: "auto", flexShrink: 0,
        }}>
          {tabs.map((t) => (
            <div key={t.index} role="tab" aria-selected={t.active} onClick={() => interactive && !t.active && sendMessage({ type: "tab_switch", index: t.index })}
              title={t.url} style={{
                display: "flex", alignItems: "center", gap: 6, maxWidth: 190, minWidth: 90, padding: "5px 10px",
                borderRadius: "8px 8px 0 0", fontSize: 10, cursor: interactive && !t.active ? "pointer" : "default",
                background: t.active ? "#ffffff" : "#cbd5e1", color: t.active ? "#0f172a" : "#475569", fontWeight: t.active ? 700 : 400,
              }}>
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1 }}>{t.title}</span>
              {tabs.length > 1 && interactive && (
                <span role="button" aria-label={`Close tab ${t.title}`} onClick={(e) => { e.stopPropagation(); sendMessage({ type: "tab_close", index: t.index }) }}
                  style={{ fontSize: 11, color: "#94a3b8", cursor: "pointer" }}>✕</span>
              )}
            </div>
          ))}
          <button type="button" aria-label="New tab" title="New tab" disabled={!interactive} onClick={() => sendMessage({ type: "tab_new" })} style={{
            border: "none", background: "transparent", fontSize: 15, color: interactive ? "#475569" : "#cbd5e1", cursor: interactive ? "pointer" : "not-allowed", padding: "2px 8px",
          }}>＋</button>
        </div>
      )}

      {/* Address bar */}
      <div style={{
        padding: "6px 12px", borderBottom: "1px solid #e2e8f0", display: "flex", alignItems: "center", gap: 6,
        background: "#ffffff", flexShrink: 0, boxShadow: "0 1px 3px #0000000a",
      }}>
        <NavButton label="←" title="Back" disabled={!interactive} onClick={() => sendMessage({ type: "nav", action: "back" })} />
        <NavButton label="→" title="Forward" disabled={!interactive} onClick={() => sendMessage({ type: "nav", action: "forward" })} />
        <NavButton label="⟳" title="Reload" disabled={!interactive} onClick={() => sendMessage({ type: "nav", action: "reload" })} />
        <form onSubmit={submitUrl} style={{ flex: 1, display: "flex" }}>
          <input
            aria-label="Address bar" value={draft} disabled={!interactive}
            onChange={(e) => setDraft(e.target.value)} onFocus={(e) => { setEditing(true); e.target.select() }} onBlur={() => setEditing(false)}
            placeholder={interactive ? "type a URL or search…" : currentUrl || "about:blank"}
            style={{
              flex: 1, background: "#f8fafc", border: `1px solid ${isRunning ? "#c4b5fd" : "#e2e8f0"}`, borderRadius: 30,
              padding: "5px 16px", fontSize: 11, fontFamily: "inherit", outline: "none",
              color: isRunning ? "#6d28d9" : "#334155", textOverflow: "ellipsis",
            }}
          />
        </form>
        {profile && !compact && (
          <span title="Saved login in use" style={{ fontSize: 9, color: "#0369a1", background: "#e0f2fe", border: "1px solid #7dd3fc", borderRadius: 20, padding: "3px 10px", flexShrink: 0 }}>
            🔐 {profile}
          </span>
        )}
        {!compact && <span title="Steps used out of the maximum" style={{ fontSize: 9, color: "#7c3aed", background: "#ede9fe", border: "1px solid #c4b5fd", borderRadius: 20, padding: "3px 10px", flexShrink: 0 }}>
          {steps.length} / {maxSteps}
        </span>}
      </div>

      {/* Hand-off / pause banner */}
      {(handoff || paused) && (
        <div role="status" style={{
          display: "flex", alignItems: "center", gap: 10, padding: "8px 14px", flexShrink: 0,
          background: handoff ? "#fef3c7" : "#ede9fe", borderBottom: `1px solid ${handoff ? "#fcd34d" : "#c4b5fd"}`,
          color: handoff ? "#92400e" : "#5b21b6", fontSize: 11,
        }}>
          <span style={{ flex: 1 }}>
            {handoff ? `🙋 The agent needs you: ${handoff.reason}` : "⏸ Paused. The browser is yours; click, scroll and type, then resume."}
          </span>
          <Btn small variant="primary" onClick={onResume}>▶ resume agent</Btn>
        </div>
      )}

      {/* Screen */}
      <div
        ref={boxRef}
        tabIndex={interactive ? 0 : -1}
        onKeyDown={handleKeyDown}
        style={{ flex: 1, position: "relative", overflow: "hidden", outline: "none", cursor: interactive ? "pointer" : "default" }}
      >
        {screenSrc ? (
          <>
            <img
              ref={imgRef} src={screenSrc} alt="Browser view" draggable={false} onClick={handleClick}
              style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain", objectPosition: "center", userSelect: "none" }}
            />
            <div style={{
              position: "absolute", top: 10, right: 10, pointerEvents: "none", background: "rgba(255,255,255,0.92)",
              border: "1px solid #c4b5fd", borderRadius: 8, padding: "5px 10px", display: "flex", alignItems: "center", gap: 6,
              boxShadow: "0 2px 8px #0000001a",
            }}>
              <div className={isRunning && !paused ? "anim-pulse" : ""} style={{
                width: 6, height: 6, borderRadius: "50%", background: isRunning && !paused ? "#7c3aed" : "#94a3b8",
                boxShadow: isRunning && !paused ? "0 0 6px #7c3aed" : "none",
              }} />
              <span style={{ fontSize: 9, color: "#7c3aed", fontWeight: 700, letterSpacing: ".08em" }}>{badge}</span>
            </div>
            {statusLine && isRunning && (
              <div style={{
                position: "absolute", left: 12, top: 10, pointerEvents: "none", background: "#7c3aedee", color: "#fff",
                borderRadius: 8, padding: "5px 10px", fontSize: 10, maxWidth: "55%",
              }}>{statusLine}</div>
            )}
            {!isRunning && <ResultPanel result={result} />}
          </>
        ) : (
          /* Empty state */
          <div style={{
            position: "absolute", inset: 0,
            display: "flex", flexDirection: "column",
            alignItems: "center", justifyContent: "center", gap: 14,
          }}>
            <div style={{ position: "relative", width: 56, height: 56 }}>
              <div className="anim-pulse" style={{
                position: "absolute", inset: 8, borderRadius: "50%",
                background: "#7c3aed", boxShadow: "0 0 20px #7c3aed66",
              }} />
              <div className="anim-orbit" style={{
                position: "absolute", inset: 0,
                display: "flex", alignItems: "center", justifyContent: "flex-start",
              }}>
                <div style={{ width: 6, height: 6, borderRadius: "50%", background: "#fff", boxShadow: "0 0 6px #7c3aed" }} />
              </div>
            </div>
            <div style={{ textAlign: "center" }}>
              <div style={{ fontSize: 13, color: "#0f172a", marginBottom: 12, fontWeight: 700 }}>
                What should I do for you?
              </div>
              <div style={{ display: "grid", gap: 9, textAlign: "left", fontSize: 11, color: "#64748b", lineHeight: 1.6, maxWidth: 300 }}>
                <div><b style={{ color: "#7c3aed" }}>1.</b> Describe a task on the left, or pick an example.</div>
                <div><b style={{ color: "#7c3aed" }}>2.</b> Watch the browser work here, or press <b>pause</b> to take over.</div>
                <div><b style={{ color: "#7c3aed" }}>3.</b> It asks before paying or entering passwords.</div>
              </div>
              <div style={{ fontSize: 10, color: "#94a3b8", marginTop: 12 }}>
                You can also use the address bar above to browse yourself.
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
