import { Btn } from "./ui"
import { MONO } from "./format"

const Section = ({ title, children }) => (
  <div style={{ marginTop: 14 }}>
    <div style={{ fontSize: 10, letterSpacing: ".14em", color: "#7c3aed", fontWeight: 700, marginBottom: 5 }}>{title}</div>
    <div style={{ fontSize: 12, color: "#334155", lineHeight: 1.7 }}>{children}</div>
  </div>
)

const Key = ({ children }) => (
  <kbd style={{ fontFamily: MONO, fontSize: 10, background: "#f1f5f9", border: "1px solid #cbd5e1", borderBottomWidth: 2, borderRadius: 5, padding: "1px 6px" }}>{children}</kbd>
)

export default function HelpModal({ onClose }) {
  return (
    <div role="dialog" aria-modal="true" aria-label="How to use Agentic Browser" onClick={onClose} style={{
      position: "fixed", inset: 0, background: "#0f172a88", display: "grid", placeItems: "center", zIndex: 70, fontFamily: MONO, padding: 12,
    }}>
      <div onClick={(e) => e.stopPropagation()} style={{ width: 520, maxWidth: "100%", maxHeight: "90vh", overflow: "auto", background: "#fff", borderRadius: 16, padding: "20px 24px", boxShadow: "0 20px 50px #0000004d" }}>
        <div style={{ display: "flex", alignItems: "center" }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: "#0f172a", flex: 1 }}>Welcome 👋 here’s how it works</div>
          <Btn small onClick={onClose} title="Close">✕</Btn>
        </div>

        <Section title="1 · TELL IT WHAT TO DO">
          Type a task in plain words, or tap 🎤 to speak it. Mention the website and what you want back, for example <i>“find the cheapest earbuds on Flipkart and list the top 5 in a table.”</i>
        </Section>
        <Section title="2 · WATCH, OR STEP IN">
          The browser on the right is live. Press <b>⏸ pause</b> at any time to take over: click, scroll, type and switch tabs yourself, then press <b>▶ resume</b> and the agent carries on from where you left it.
        </Section>
        <Section title="3 · YOU APPROVE RISKY STEPS">
          Before it pays, buys, or types a password or card number, it stops and asks you. Nothing risky happens without your OK. If a captcha or login blocks the way, it asks you to handle it.
        </Section>
        <Section title="4 · STAY SIGNED IN">
          Under <b>Login</b> in the task panel, pick <b>+ New login</b>, sign in to your site once, and it’s remembered for next time and for scheduled workflows. Logins are stored on the server, so use an access token and delete a login when you’re done with it.
        </Section>
        <Section title="5 · KEEP WHAT YOU FIND">
          Results with several items appear as a table you can download as CSV or Excel. <b>☰ library</b> keeps your history (replay any run), saved workflows that run on a schedule with price alerts, and notes the agent should always remember.
        </Section>

        <Section title="SHORTCUTS">
          <Key>Ctrl</Key> + <Key>Enter</Key> run the task &nbsp; <Key>/</Key> jump to the task box &nbsp; <Key>Esc</Key> close panels &nbsp; <Key>?</Key> this help
        </Section>

        <div style={{ textAlign: "right", marginTop: 18 }}>
          <Btn variant="primary" onClick={onClose}>Got it</Btn>
        </div>
      </div>
    </div>
  )
}
