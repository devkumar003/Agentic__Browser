import { useCallback, useEffect, useRef, useState } from "react"

// Voice input via the browser's Web Speech API (Chrome/Edge/Safari). No server involved.
export function useVoice(onText, lang = "en-IN") {
  const Recognition = typeof window !== "undefined" && (window.SpeechRecognition || window.webkitSpeechRecognition)
  const [listening, setListening] = useState(false)
  const recRef = useRef(null)
  const cbRef = useRef(onText)
  cbRef.current = onText

  useEffect(() => () => recRef.current?.abort?.(), [])

  const toggle = useCallback(() => {
    if (!Recognition) return
    if (recRef.current) { recRef.current.stop(); return }
    const rec = new Recognition()
    rec.lang = lang
    rec.interimResults = false
    rec.continuous = false
    rec.onresult = (e) => {
      const text = Array.from(e.results).map((r) => r[0].transcript).join(" ").trim()
      if (text) cbRef.current(text)
    }
    rec.onend = () => { recRef.current = null; setListening(false) }
    rec.onerror = () => { recRef.current = null; setListening(false) }
    recRef.current = rec
    setListening(true)
    rec.start()
  }, [Recognition, lang])

  return { supported: !!Recognition, listening, toggle }
}
