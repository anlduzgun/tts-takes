import type { ActiveTrack, RegionNote } from '@/types'

/**
 * Cross-component app commands (Command Palette → views, header → onboarding, …).
 * Fire-and-forget DOM CustomEvents so producers and consumers stay decoupled.
 */
export interface AppEventMap {
  /** Ask the open NotebookView to append a synthesis cell (focuses its textarea). */
  'tts:add-cell': { kind?: 'synth' | 'markdown' | 'compare' }
  /** Ask the open NotebookView to scroll to / focus a cell. */
  'tts:focus-cell': { cellId: string }
  /** Ask the open ScriptStudioView to scroll to / focus a line. */
  'tts:focus-line': { lineId: string }
  /** Play the script's Full Cut (picked takes in order). */
  'tts:play-full-cut': Record<string, never>
  /** Open the Export panel in Script Studio. */
  'tts:open-export': Record<string, never>
  'tts:region-note': { track: ActiveTrack; range: Omit<RegionNote, 'id'> & { id?: string } }
}

export type AppEventName = keyof AppEventMap

export function emitApp<K extends AppEventName>(name: K, detail: AppEventMap[K]) {
  window.dispatchEvent(new CustomEvent(name, { detail }))
}

/** Subscribe; returns an unsubscribe function (use inside useEffect). */
export function onApp<K extends AppEventName>(name: K, cb: (detail: AppEventMap[K]) => void): () => void {
  const h = (e: Event) => cb((e as CustomEvent<AppEventMap[K]>).detail)
  window.addEventListener(name, h)
  return () => window.removeEventListener(name, h)
}

/** True when keyboard focus is in a control that owns its own keys (Space/letters must not be hijacked). */
export function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  if (!el || !el.tagName) return false
  if (el.isContentEditable) return true
  return /^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName) || Boolean(el.closest('[contenteditable="true"]'))
}
