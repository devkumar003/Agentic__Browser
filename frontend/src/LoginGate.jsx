import { useState } from "react"
import { Btn } from "./ui"
import { MONO, inputStyle } from "./format"

export default function LoginGate({ onSubmit, error, busy }) {
  const [value, setValue] = useState("")
  return (
    <div style={{ height: "100vh", display: "grid", placeItems: "center", background: "#f8fafc", fontFamily: MONO }}>
      <form
        onSubmit={(e) => { e.preventDefault(); if (value.trim()) onSubmit(value.trim()) }}
        style={{ width: 320, background: "#fff", border: "1px solid #e2e8f0", borderRadius: 14, padding: 22, boxShadow: "0 4px 20px #0000000d" }}
      >
        <div style={{ fontSize: 13, fontWeight: 700, letterSpacing: ".2em", color: "#0f172a" }}>Agentic Browser</div>
        <div style={{ fontSize: 10, color: "#94a3b8", margin: "4px 0 16px" }}>this server is private — enter your access token</div>
        <input
          type="password" autoFocus value={value} onChange={(e) => setValue(e.target.value)}
          placeholder="access token" style={inputStyle} aria-label="Access token"
        />
        {error && <div style={{ fontSize: 10, color: "#dc2626", marginTop: 8 }}>{error}</div>}
        <Btn variant="primary" style={{ width: "100%", justifyContent: "center", marginTop: 14 }} disabled={busy || !value.trim()} onClick={() => value.trim() && onSubmit(value.trim())}>
          {busy ? "checking…" : "unlock"}
        </Btn>
      </form>
    </div>
  )
}
