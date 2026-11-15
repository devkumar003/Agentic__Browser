// Small shared UI components (inline-styled to match the existing look).
import { MONO, STATUS_COLORS } from "./format"

const VARIANTS = {
  primary: { bg: "#7c3aed", fg: "#fff", border: "#7c3aed" },
  ghost:   { bg: "#fff", fg: "#475569", border: "#e2e8f0" },
  danger:  { bg: "#fee2e2", fg: "#dc2626", border: "#fca5a5" },
  good:    { bg: "#dcfce7", fg: "#15803d", border: "#86efac" },
  warn:    { bg: "#fef3c7", fg: "#b45309", border: "#fcd34d" },
}

export function Btn({ children, onClick, variant = "ghost", disabled, small, title, style, href, download }) {
  const v = VARIANTS[variant]
  const common = {
    background: disabled ? "#f1f5f9" : v.bg, color: disabled ? "#94a3b8" : v.fg,
    border: `1px solid ${disabled ? "#e2e8f0" : v.border}`, borderRadius: 8,
    padding: small ? "3px 9px" : "6px 13px", fontSize: small ? 10 : 11, fontWeight: 700,
    fontFamily: MONO, cursor: disabled ? "not-allowed" : "pointer", textDecoration: "none",
    display: "inline-flex", alignItems: "center", gap: 5, whiteSpace: "nowrap", ...style,
  }
  if (href && !disabled) return <a href={href} download={download} title={title} style={common}>{children}</a>
  return <button type="button" title={title} onClick={disabled ? undefined : onClick} disabled={disabled} style={common}>{children}</button>
}

export function Chip({ children, color = "#7c3aed", bg = "#ede9fe" }) {
  return <span style={{ fontSize: 9, color, background: bg, border: `1px solid ${color}33`, padding: "2px 8px", borderRadius: 10, whiteSpace: "nowrap" }}>{children}</span>
}

export function StatusChip({ status }) {
  const [fg, bg] = STATUS_COLORS[status] || ["#64748b", "#f1f5f9"]
  return <Chip color={fg} bg={bg}>{status}</Chip>
}

