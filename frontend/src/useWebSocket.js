import { useEffect, useRef, useState, useCallback } from "react"
import { wsUrl } from "./api"

// Connects while `enabled`, and reconnects with backoff if the socket drops.
export function useWebSocket(onMessage, { token = "", enabled = true, onBinary } = {}) {
  const [status, setStatus] = useState("idle")
  const wsRef = useRef(null)
  const handlerRef = useRef(onMessage)
  handlerRef.current = onMessage
  const binaryRef = useRef(onBinary)
  binaryRef.current = onBinary

  useEffect(() => {
    if (!enabled) return undefined
    let closedByUs = false
    let retry = 0
    let timer = null

    const connect = () => {
      setStatus("connecting")
      const ws = new WebSocket(wsUrl(token))
      ws.binaryType = "blob"                       // live JPEG frames arrive as binary messages
      wsRef.current = ws

      ws.onopen = () => { retry = 0; setStatus("connected") }
      ws.onmessage = (event) => {
        if (typeof event.data !== "string") { binaryRef.current?.(event.data); return }
        try { handlerRef.current(JSON.parse(event.data)) } catch (e) { console.error("Bad message", e) }
      }
      ws.onerror = () => setStatus("error")
      ws.onclose = () => {
        if (closedByUs) return
        setStatus("idle")
        retry += 1
        timer = setTimeout(connect, Math.min(1000 * 2 ** (retry - 1), 10000))
      }
    }

    connect()
    return () => {
      closedByUs = true
      clearTimeout(timer)
      const ws = wsRef.current
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) ws.close()
    }
  }, [token, enabled])

  const sendMessage = useCallback((payload) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload))
    }
  }, [])

  return { status, sendMessage }
}
