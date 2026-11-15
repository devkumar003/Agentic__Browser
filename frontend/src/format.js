// Shared constants and formatting helpers.
export const MONO = "'Courier New', monospace"

export const STATUS_COLORS = {
  done: ["#15803d", "#dcfce7"], running: ["#7c3aed", "#ede9fe"], error: ["#dc2626", "#fee2e2"],
  stopped: ["#64748b", "#f1f5f9"], blocked: ["#b45309", "#fef3c7"], incomplete: ["#b45309", "#fef3c7"],
}

export const inputStyle = {
  width: "100%", boxSizing: "border-box", border: "1px solid #e2e8f0", borderRadius: 8,
  padding: "6px 9px", fontSize: 11, fontFamily: MONO, outline: "none", background: "#fff",
}

export function fmtTime(ts) {
  if (!ts) return "—"
  return new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
}

export function fmtInterval(min) {
  if (!min) return "manual"
  if (min % 1440 === 0) return `every ${min / 1440}d`
  if (min % 60 === 0) return `every ${min / 60}h`
  return `every ${min}m`
}

export function fmtMoney(usd) {
  if (!usd) return "$0"
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`
}

// ---------- plain-language step descriptions ----------

export const EXAMPLE_TASKS = [
  { icon: "🛒", title: "Compare prices", task: "Go to flipkart.com, search for earbuds under ₹1000 and list the top 5 with their prices" },
  { icon: "🚌", title: "Check bus fares", task: "Go to goibibo.com and find bus fares from Indore to Bhopal for tomorrow" },
  { icon: "📖", title: "Look something up", task: "Search Wikipedia for the Eiffel Tower and tell me when it was built and how tall it is" },
  { icon: "📰", title: "Read the news", task: "Open news.ycombinator.com and summarise the top 5 stories" },
]

export function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, "") } catch { return url || "" }
}

const q = (s) => (s ? `“${String(s).slice(0, 42)}”` : "")

// One short sentence a non-technical person understands.
export function describeStep(step) {
  if (!step) return ""
  const label = step.label ? q(step.label) : step.id != null ? `item #${step.id}` : ""
  switch (step.action) {
    case "navigate": return `Opened ${hostOf(step.url)}`
    case "click": return label ? `Clicked ${label}` : "Clicked a button"
    case "click_at": return "Clicked on the screen"
    case "type": return label ? `Typed ${q(step.text)} into ${label}` : `Typed ${q(step.text)}`
    case "type_keys": return `Typed ${q(step.text)}`
    case "select": return `Chose ${q(step.value ?? step.label)}`
    case "press": return `Pressed ${step.key}`
    case "scroll": return `Scrolled ${step.direction || "down"}`
    case "wait": return "Waited for the page"
    case "extract": case "extract_bus_cards": return "Read information from the page"
    case "new_tab": return "Opened a new tab"
    case "switch_tab": return "Switched tab"
    case "close_tab": return "Closed a tab"
    case "back": return "Went back"
    case "forward": return "Went forward"
    case "ask_user": return "Asked for your help"
    case "human_handoff": return "You took over"
    case "finish": return "Finished"
    default: return step.action
  }
}

// Turn technical failures into something actionable.
export function friendlyError(message) {
  const m = String(message || "")
  const lower = m.toLowerCase()
  if (lower.includes("quota") || lower.includes("429") || lower.includes("resource_exhausted"))
    return "The AI model is busy or out of quota. Wait a minute, or pick a different model."
  if (lower.includes("no llm available")) return "No AI model is set up on the server. Add a Gemini or Groq key."
  if (lower.includes("task limit")) return "You have reached the hourly task limit. Try again later."
  if (lower.includes("busy")) return "The server is busy right now. Try again in a minute."
  if (lower.includes("stopped after")) return "The agent ran out of steps before finishing. You can take over, or run a more specific task."
  return m || "Something went wrong."
}

export function describeFailure(step) {
  const e = String(step?.error || "")
  if (e.includes("No element matched")) return "Couldn't find that on the page"
  if (e.includes("DENIED")) return "You said no, so it was skipped"
  if (e.toLowerCase().includes("blocked")) return "That address isn't allowed"
  if (e.toLowerCase().includes("timeout")) return "The page took too long"
  return "Didn't work, trying another way"
}
