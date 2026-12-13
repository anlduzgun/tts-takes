/**
 * Tiny external toast store. Toasts are reserved for errors (optionally with an
 * action button) and 6-second Undo bars after destructive deletes.
 * Rendered by <ToastStack/> in App.
 */
import { useSyncExternalStore } from 'react'

export interface ToastItem {
  id: number
  kind: 'error' | 'undo' | 'info'
  message: string
  /** Optional action button, e.g. { label: 'Open Model Hub', run }. For 'undo' toasts this is the Undo action. */
  action?: { label: string; run: () => void | Promise<void> }
  /** Auto-dismiss after this many ms (undo: 6000, error: 8000, info: 3500). */
  ttl: number
  created: number
}

let items: ToastItem[] = []
let nextId = 1
const listeners = new Set<() => void>()
const timers = new Map<number, number>()

function emit() {
  for (const l of listeners) l()
}

function push(t: Omit<ToastItem, 'id' | 'created'>): number {
  const id = nextId++
  items = [...items, { ...t, id, created: Date.now() }].slice(-4)
  timers.set(
    id,
    window.setTimeout(() => dismiss(id), t.ttl),
  )
  emit()
  return id
}

export function dismiss(id: number) {
  const tm = timers.get(id)
  if (tm !== undefined) clearTimeout(tm)
  timers.delete(id)
  const before = items.length
  items = items.filter((t) => t.id !== id)
  if (items.length !== before) emit()
}

export const toast = {
  error: (message: string, action?: ToastItem['action']) => push({ kind: 'error', message, action, ttl: 8000 }),
  info: (message: string) => push({ kind: 'info', message, ttl: 3500 }),
  /** Show a 6 s Undo bar. `onUndo` runs once if the user clicks Undo. */
  undo: (message: string, onUndo: () => void | Promise<void>) =>
    push({ kind: 'undo', message, action: { label: 'Undo', run: onUndo }, ttl: 6000 }),
  dismiss,
}

function subscribe(cb: () => void) {
  listeners.add(cb)
  return () => {
    listeners.delete(cb)
  }
}

export function useToasts(): ToastItem[] {
  return useSyncExternalStore(subscribe, () => items)
}
