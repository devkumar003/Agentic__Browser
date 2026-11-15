import { useCallback, useEffect, useRef, useState } from "react"
import { api, getToken, setToken } from "./api"
import { useWebSocket } from "./useWebSocket"
import { useVoice } from "./useVoice"
import CommandPanel from "./CommandPanel"
import BrowserHero from "./BrowserHero"
import ConfirmModal from "./ConfirmModal"
import Library from "./Library"
import LoginGate from "./LoginGate"
import HelpModal from "./HelpModal"
import { useMediaQuery } from "./useMediaQuery"
import { Btn } from "./ui"
import { MONO, fmtMoney } from "./format"

const MAX_STEPS = 20

export default function App() {
  // ---------- access gate ----------
  const [gate, setGate] = useState("loading")        // loading | login | ok
  const [config, setConfig] = useState(null)
  const [token, setTokenState] = useState(getToken())
  const [authError, setAuthError] = useState("")
  const [authBusy, setAuthBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    let tries = 0
    const check = async () => {
      try {
        const cfg = await api("/api/config", { token: "" })
        if (cancelled) return
        setConfig(cfg)
        if (!cfg.auth_required) { setGate("ok"); return }
        const saved = getToken()
        if (saved) {
          try { await api("/api/auth/check", { token: saved }); if (!cancelled) setGate("ok"); return } catch (e) {
            if (e.status !== 401) throw e
            setToken(""); setTokenState("")
          }
        }
        if (!cancelled) setGate("login")
      } catch {
        tries += 1                                   // server may be waking up (free hosting)
        if (tries >= 20) { if (!cancelled) setGate("ok"); return }
        if (!cancelled) setTimeout(check, 3000)
      }
    }
    check()
    return () => { cancelled = true }
  }, [])

  const submitToken = async (value) => {
    setAuthBusy(true); setAuthError("")
    try {
      await api("/api/auth/check", { token: value })
      setToken(value); setTokenState(value); setGate("ok")
    } catch (e) {
      setAuthError(e.status === 401 ? "That token is not correct." : `Could not reach the server: ${e.message}`)
    } finally { setAuthBusy(false) }
  }

  // ---------- agent state ----------
  const [screenSrc, setScreenSrc] = useState(null)
  const [currentUrl, setCurrentUrl] = useState("")
  const [tabs, setTabs] = useState([])
  const [steps, setSteps] = useState([])
  const [agentStatus, setAgentStatus] = useState("idle")
  const [task, setTask] = useState("")
  const [result, setResult] = useState(null)
  const [errorMsg, setErrorMsg] = useState("")
  const [statusLine, setStatusLine] = useState("")
  const [paused, setPaused] = useState(false)
  const [pausing, setPausing] = useState(false)
  const [handoff, setHandoff] = useState(null)
  const [confirmReq, setConfirmReq] = useState(null)
  const [usage, setUsage] = useState(null)
  const [provider, setProvider] = useState("auto")
  const [toasts, setToasts] = useState([])
  const [libOpen, setLibOpen] = useState(false)
  const [libTab, setLibTab] = useState("history")
  const [unread, setUnread] = useState(0)
  const [profile, setProfile] = useState(null)
  const [profiles, setProfiles] = useState([])
  const [showHelp, setShowHelp] = useState(false)
  const [showConn, setShowConn] = useState(false)
  const compact = useMediaQuery("(max-width: 900px)")
  const toastId = useRef(0)
  const lastFrame = useRef(null)
  const streaming = useRef(false)

  const toast = useCallback((text, tone = "info") => {
    const id = ++toastId.current
    setToasts((t) => [...t, { id, text, tone }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 7000)
  }, [])

  const refreshAlerts = useCallback(() => {
    api("/api/alerts").then((a) => setUnread(a.filter((x) => !x.seen).length)).catch(() => {})
  }, [])
  useEffect(() => { if (gate === "ok") refreshAlerts() }, [gate, refreshAlerts])

  const refreshProfiles = useCallback(() => {
    api("/api/profiles").then(setProfiles).catch(() => {})
  }, [])
  useEffect(() => { if (gate === "ok") refreshProfiles() }, [gate, refreshProfiles])

  // first visit: show the short "how it works" guide
  useEffect(() => {
    if (gate !== "ok") return
    try { if (!localStorage.getItem("ab_help_seen")) setShowHelp(true) } catch { /* ignore */ }
  }, [gate])
  const closeHelp = () => {
    setShowHelp(false)
    try { localStorage.setItem("ab_help_seen", "1") } catch { /* ignore */ }
  }

  const clearLive = () => { setPaused(false); setPausing(false); setHandoff(null); setStatusLine(""); setConfirmReq(null) }

  const handleMessage = useCallback((m) => {
    switch (m.type) {
      case "ready":
        streaming.current = false; setAgentStatus("idle"); clearLive(); break
      case "screenshot": if (!streaming.current) setScreenSrc(`data:image/png;base64,${m.data}`); break
      case "url": setCurrentUrl(m.data); break
      case "tabs": setTabs(m.data); break
      case "step":
        if (m.screenshot && !streaming.current) setScreenSrc(`data:image/png;base64,${m.screenshot}`)
        if (m.url) setCurrentUrl(m.url)
        setStatusLine("")
        setSteps((prev) => [...prev, m.action])
        break
      case "status": setStatusLine(m.data); break
      case "usage": setUsage(m); break
      case "pausing": setPausing(true); break
      case "paused": setPaused(true); setPausing(false); break
      case "resumed": setPaused(false); setPausing(false); setHandoff(null); break
      case "handoff": setHandoff({ reason: m.reason, kind: m.kind }); break
      case "confirm_request": setConfirmReq(m); break
      case "confirm_closed": setConfirmReq((c) => (c && c.id === m.id ? null : c)); break
      case "done":
        clearLive()
        setResult({ text: m.result || "", data: m.data, status: m.status, runId: m.run_id })
        if (m.usage) setUsage({ ...m.usage })
        setAgentStatus("done")
        break
      case "error":
        clearLive(); setErrorMsg(m.data || "Something went wrong"); setAgentStatus("error"); break
      case "profile":
        setProfile(m.data.name)
        if (m.data.saved) { toast(`🔐 Login saved to “${m.data.name}”`); refreshProfiles() }
        else if (m.data.name && m.data.loaded) toast(`🔐 Using saved login “${m.data.name}”`)
        else if (m.data.name) toast(`🔐 New login “${m.data.name}”: sign in on the site and it will be saved automatically`)
        else toast("Private session (no saved login)")
        break
      case "notice": toast(m.data, "warn"); break
      case "alert": setUnread((n) => n + 1); toast(`🔔 ${m.message}`, "alert"); break
      default: break
    }
  }, [toast, refreshProfiles])

  // Live frames from the server arrive as binary JPEGs.
  const handleBinary = useCallback((blob) => {
    const url = URL.createObjectURL(blob)
    streaming.current = true
    setScreenSrc(url)
    const old = lastFrame.current
    lastFrame.current = url
    if (old) setTimeout(() => URL.revokeObjectURL(old), 1500)
  }, [])

  const { status, sendMessage } = useWebSocket(handleMessage, { token, enabled: gate === "ok", onBinary: handleBinary })

  // "Connecting…" banner, shown only if it takes more than a moment.
  useEffect(() => {
    if (status === "connected") { setShowConn(false); return undefined }
    const t = setTimeout(() => setShowConn(true), 2500)
    return () => clearTimeout(t)
  }, [status])

  const handleRun = (text) => {
    const instruction = (typeof text === "string" ? text : task).trim()   // button clicks pass an event, follow-ups pass text
    if (!instruction || isRunning) return
    setTask(instruction)
    setSteps([]); setResult(null); setErrorMsg(""); setUsage(null); clearLive()
    setAgentStatus("running")
    sendMessage({ type: "task", instruction, provider })
  }
  const changeProfile = (name) => { setProfile(name); sendMessage({ type: "use_profile", name }) }
  const saveProfile = () => sendMessage({ type: "save_profile" })
  const handleStop = () => { sendMessage({ type: "stop" }) }
  const handlePause = () => { setPausing(true); sendMessage({ type: "pause" }) }
  const handleResume = () => { sendMessage({ type: "resume" }) }
  const answerConfirm = (approved) => {
    if (confirmReq) sendMessage({ type: "confirm_response", id: confirmReq.id, approved })
    setConfirmReq(null)
  }

  // keyboard shortcuts: "/" focus the task box, "?" help, Esc closes panels
  useEffect(() => {
    const onKey = (e) => {
      const el = e.target
      const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)
      if (e.key === "Escape") { if (showHelp) closeHelp(); else setLibOpen(false); return }
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return
      if (e.key === "/") { e.preventDefault(); document.getElementById("task-input")?.focus() }
      if (e.key === "?") { e.preventDefault(); setShowHelp(true) }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [showHelp])

  const voice = useVoice((text) => setTask((t) => (t ? `${t} ${text}` : text)))
  const isRunning = agentStatus === "running"
  const interactive = status === "connected" && (!isRunning || paused)

  if (gate === "loading") {
    return <div style={{ height: "100vh", display: "grid", placeItems: "center", fontFamily: MONO, color: "#64748b", fontSize: 12 }}>connecting to server…</div>
  }
  if (gate === "login") return <LoginGate onSubmit={submitToken} error={authError} busy={authBusy} />

  return (
    <div style={{
      background: "#f8fafc", height: "100vh", display: "flex", flexDirection: "column",
      overflow: "hidden", fontFamily: MONO, position: "relative",
    }}>
      <Navbar
        status={status} agentStatus={agentStatus} steps={steps} isRunning={isRunning}
        paused={paused} pausing={pausing} usage={usage} unread={unread}
        onStop={handleStop} onPause={handlePause} onResume={handleResume}
        onLibrary={() => setLibOpen((o) => !o)} onHelp={() => setShowHelp(true)}
      />
      {showConn && status !== "connected" && (
        <div role="status" style={{ background: "#fffbeb", borderBottom: "1px solid #fcd34d", color: "#92400e", fontSize: 11, padding: "6px 20px" }}>
          ⏳ Connecting to the server… free hosting can take up to a minute to wake up. This reconnects by itself.
        </div>
      )}
      <div style={{ display: "flex", flexDirection: compact ? "column" : "row", flex: 1, overflow: "hidden", position: "relative" }}>
        <CommandPanel
          task={task} setTask={setTask} steps={steps} agentStatus={agentStatus} wsStatus={status}
          isRunning={isRunning} onRun={handleRun}
          provider={provider} setProvider={setProvider} providers={config?.providers || []}
          voice={voice} errorMsg={errorMsg} resultStatus={result?.status} statusLine={statusLine}
          compact={compact} profile={profile} profiles={profiles}
          onProfileChange={changeProfile} onSaveProfile={saveProfile} onFollowUp={handleRun}
        />
        <BrowserHero
          screenSrc={screenSrc} profile={profile} compact={compact} currentUrl={currentUrl} isRunning={isRunning} steps={steps} maxSteps={MAX_STEPS}
          sendMessage={sendMessage} interactive={interactive} result={result} tabs={tabs}
          paused={paused} pausing={pausing} handoff={handoff} statusLine={statusLine} onResume={handleResume}
        />
        {libOpen && (
          <Library
            tab={libTab} setTab={setLibTab} onClose={() => setLibOpen(false)} unreadAlerts={unread} onAlertsChanged={refreshAlerts}
            compact={compact} encrypted={config?.profiles_encrypted} onProfilesChanged={refreshProfiles}
            onRerun={(instruction) => { setTask(instruction); setLibOpen(false); toast("Task loaded. Press run to start it again.") }}
          />
        )}
      </div>

      <ConfirmModal request={confirmReq} onAnswer={answerConfirm} />
      {showHelp && <HelpModal onClose={closeHelp} />}

      <div aria-live="polite" style={{ position: "fixed", top: 64, right: 16, display: "grid", gap: 8, zIndex: 60, maxWidth: 340 }}>
        {toasts.map((t) => (
          <div key={t.id} style={{
            background: t.tone === "alert" ? "#fffbeb" : t.tone === "warn" ? "#fff1f2" : "#fff",
            border: `1px solid ${t.tone === "alert" ? "#fcd34d" : t.tone === "warn" ? "#fca5a5" : "#e2e8f0"}`,
            borderRadius: 10, padding: "8px 12px", fontSize: 11, color: "#0f172a", boxShadow: "0 4px 14px #0000001a",
          }}>{t.text}</div>
        ))}
      </div>
    </div>
  )
}

function Navbar({ status, agentStatus, steps, isRunning, paused, pausing, usage, unread, onStop, onPause, onResume, onLibrary, onHelp }) {
  const isDone  = agentStatus === "done"
  const isError = agentStatus === "error"

  const statusLabel =
    isRunning         ? (paused ? "paused" : pausing ? "pausing…" : "running") :
    isDone            ? "complete"   :
    isError           ? "error"      :
    status === "connected"  ? "connected"  :
    status === "connecting" ? "connecting" :
    "idle"

  const accent = isRunning ? "#7c3aed" : isDone ? "#059669" : isError ? "#dc2626" :
    status === "connected" ? "#7c3aed" : status === "connecting" ? "#d97706" : "#94a3b8"

  return (
    <div style={{
      background: "#ffffff",
      borderBottom: "1px solid #e2e8f0",
      padding: "10px 20px",
      display: "flex", flexWrap: "wrap",
      alignItems: "center",
      gap: 10,
      flexShrink: 0,
      boxShadow: "0 1px 3px #0000000a",
    }}>

      {/* Orb logo */}
      <div style={{ position: "relative", width: 30, height: 30, flexShrink: 0 }}>
        <div className="anim-pulse" style={{
          position: "absolute", inset: 5, borderRadius: "50%",
          background: "#7c3aed",
          boxShadow: "0 0 14px #7c3aed66",
        }} />
        <div className="anim-orbit" style={{
          position: "absolute", inset: 0,
          display: "flex", alignItems: "center", justifyContent: "flex-start",
        }}>
          <div style={{ width: 4, height: 4, borderRadius: "50%", background: "#fff", boxShadow: "0 0 4px #fff" }} />
        </div>
      </div>

      <div>
        <div style={{ fontSize: 13, fontWeight: 700, letterSpacing: ".2em", color: "#0f172a" }}>
          Agentic Browser
        </div>
        <div style={{ fontSize: 9, color: "#94a3b8", letterSpacing: ".1em", marginTop: 1 }}>
          autonomous web agent
        </div>
      </div>

      <div style={{ flex: 1 }} />

      {usage && usage.calls > 0 && (
        <div title="Tokens used by the AI model for this task. Cost is an estimate; set PRICE_PER_M_INPUT / PRICE_PER_M_OUTPUT on the server for exact prices."
          style={{ fontSize: 10, color: "#64748b", background: "#f1f5f9", border: "1px solid #e2e8f0", borderRadius: 20, padding: "4px 10px" }}>
          {(usage.prompt_tokens + usage.completion_tokens).toLocaleString()} tok · ~{fmtMoney(usage.cost)}
        </div>
      )}
      <Btn onClick={onLibrary} title="History, workflows, memory, logins, alerts">☰ library{unread > 0 ? ` 🔔${unread}` : ""}</Btn>
      <Btn onClick={onHelp} title="How it works (press ?)">?</Btn>

      {/* Step ring */}
      <div style={{ position: "relative", width: 36, height: 36, flexShrink: 0 }}>
        <svg width="36" height="36" viewBox="0 0 36 36">
          <circle cx="18" cy="18" r="14" fill="none" stroke="#e2e8f0" strokeWidth="2.5" />
          <circle cx="18" cy="18" r="14" fill="none" stroke={accent}
            strokeWidth="2.5"
            strokeDasharray={`${Math.min(steps.length * 8.8, 88)} 88`}
            strokeDashoffset="22"
            strokeLinecap="round"
            transform="rotate(-90 18 18)"
          />
        </svg>
        <div style={{
          position: "absolute", inset: 0,
          display: "flex", alignItems: "center", justifyContent: "center",
          fontSize: 10, color: accent, fontWeight: 700,
        }}>
          {steps.length}
        </div>
      </div>

      {/* Status pill */}
      <div style={{
        display: "flex", alignItems: "center", gap: 7,
        background: `${accent}15`,
        border: `1px solid ${accent}40`,
        borderRadius: 20, padding: "5px 12px",
      }}>
        <div style={{ position: "relative", width: 8, height: 8, flexShrink: 0 }}>
          <div className={isRunning ? "anim-pulse" : ""} style={{
            position: "absolute", inset: 0, borderRadius: "50%", background: accent,
          }} />
          {isRunning && (
            <div className="anim-ripple" style={{
              position: "absolute", inset: 0, borderRadius: "50%", background: accent,
            }} />
          )}
        </div>
        <span style={{ fontSize: 10, color: accent, letterSpacing: ".04em" }}>{statusLabel}</span>
      </div>

      {/* Pause / resume / stop */}
      {isRunning && (paused
        ? <Btn variant="primary" onClick={onResume}>▶ resume</Btn>
        : <Btn variant="warn" onClick={onPause} disabled={pausing}>{pausing ? "pausing…" : "⏸ pause"}</Btn>)}
      {isRunning && (
        <div onClick={onStop} style={{
          background: "#fee2e2", border: "1px solid #fca5a5",
          borderRadius: 10, padding: "6px 14px", cursor: "pointer",
        }}>
          <span style={{ fontSize: 11, color: "#dc2626", fontWeight: 700 }}>■ stop</span>
        </div>
      )}
    </div>
  )
}
