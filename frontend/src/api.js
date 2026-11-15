// Backend address. Set VITE_WS_URL in frontend/.env.local (e.g. ws://localhost:8000/ws) for local dev.
export const WS_BASE = import.meta.env.VITE_WS_URL || "wss://agentic-browser-dv2x.onrender.com/ws"
export const API_BASE = WS_BASE.replace(/^ws/, "http").replace(/\/ws\/?$/, "")

const TOKEN_KEY = "agentic_browser_token"

export function getToken() {
  try { return localStorage.getItem(TOKEN_KEY) || "" } catch { return "" }
}

export function setToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch { /* storage unavailable */ }
}

export function wsUrl(token) {
  return token ? `${WS_BASE}?token=${encodeURIComponent(token)}` : WS_BASE
}

export async function api(path, { method = "GET", body, token } = {}) {
  const t = token ?? getToken()
  const res = await fetch(API_BASE + path, {
    method,
    headers: {
      ...(t ? { Authorization: `Bearer ${t}` } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const j = await res.json()
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)
    } catch { /* not JSON */ }
    const err = new Error(detail || `HTTP ${res.status}`)
    err.status = res.status
    throw err
  }
  return res.json()
}

// URL usable in <img src> / <a href> (they cannot send an Authorization header).
export function assetUrl(path) {
  const t = getToken()
  return `${API_BASE}${path}${t ? (path.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(t) : ""}`
}
