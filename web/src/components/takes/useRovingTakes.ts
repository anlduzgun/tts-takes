import { useEffect, useRef } from 'react'
import { isTypingTarget } from '@/lib/appEvents'

export interface RovingTakeHandlers {
  /** S */
  star?: (id: string) => void
  /** H */
  hide?: (id: string) => void
  /** P */
  pick?: (id: string) => void
  /** F */
  tweak?: (id: string) => void
  /** R */
  reroll?: (id: string) => void
  /** A — pin focused take to slot A */
  pinA?: (id: string) => void
  /** ⇧B — pin focused take to slot B (and start A/B if A is set) */
  pinB?: (id: string) => void
  /** 1–9 — `n` is 1-based; `focusedId` may be null */
  playNth?: (n: number, focusedId: string | null) => void
}

export interface UseRovingTakesOptions {
  /** Take ids in visual order (what J/K walk through). */
  ids: string[]
  focusedId: string | null
  setFocusedId: (id: string | null) => void
  handlers: RovingTakeHandlers
  enabled?: boolean
  /** Scroll the focused row into view (looks up `[data-take-id]`). Default true. */
  scroll?: boolean
}

/**
 * View-level roving focus over take rows: J/K/↑/↓ move focus, 1–9 play nth,
 * S/H/P/F/R/A act on the focused take, ⇧B pins to slot B.
 * Never handles Space, bare B, L, ⇧L, ⌘K or ? (owned by App). Bails while typing.
 */
export function useRovingTakes({ ids, focusedId, setFocusedId, handlers, enabled = true, scroll = true }: UseRovingTakesOptions) {
  const ref = useRef({ ids, focusedId, setFocusedId, handlers, scroll })
  ref.current = { ids, focusedId, setFocusedId, handlers, scroll }

  useEffect(() => {
    if (!enabled) return
    const scrollTo = (id: string) => {
      if (!ref.current.scroll) return
      const sel = `[data-take-id="${typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(id) : id}"]`
      document.querySelector(sel)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (isTypingTarget(e.target) || document.querySelector('[aria-modal="true"]')) return
      const { ids: list, focusedId: cur, setFocusedId: setCur, handlers: h } = ref.current
      const key = e.key
      const lower = key.length === 1 ? key.toLowerCase() : key

      // Navigation
      if (key === 'ArrowDown' || key === 'ArrowUp' || ((lower === 'j' || lower === 'k') && !e.shiftKey)) {
        if (list.length === 0) return
        e.preventDefault()
        const dir = key === 'ArrowDown' || lower === 'j' ? 1 : -1
        const idx = cur ? list.indexOf(cur) : -1
        const next = idx < 0 ? (dir > 0 ? 0 : list.length - 1) : Math.max(0, Math.min(list.length - 1, idx + dir))
        setCur(list[next])
        scrollTo(list[next])
        return
      }

      if (/^[1-9]$/.test(key) && !e.shiftKey) {
        if (!h.playNth) return
        e.preventDefault()
        h.playNth(parseInt(key, 10), cur)
        return
      }

      // ⇧B (bare B is the global A/B toggle — never handled here)
      if (lower === 'b') {
        if (e.shiftKey && cur && h.pinB) {
          e.preventDefault()
          h.pinB(cur)
        }
        return
      }

      if (e.shiftKey) return // ⇧L etc. belong to App
      if (!cur || !list.includes(cur)) return
      const map: Record<string, ((id: string) => void) | undefined> = {
        s: h.star,
        h: h.hide,
        p: h.pick,
        f: h.tweak,
        r: h.reroll,
        a: h.pinA,
      }
      const fn = map[lower]
      if (fn) {
        e.preventDefault()
        fn(cur)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled])
}
