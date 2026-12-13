import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import { cn } from './ui'

export interface PaletteCommand {
  id: string
  label: string
  group: string
  hint?: string
  keywords?: string
  icon?: React.ReactNode
  run: () => void
}

const LIMIT = 50

/** Subsequence score: higher is better, -1 = no match. Rewards word starts and consecutive runs. */
function fuzzy(needle: string, hay: string): number {
  if (!needle) return 0
  const h = hay.toLowerCase()
  const direct = h.indexOf(needle)
  if (direct >= 0) {
    const atWord = direct === 0 || /[\s\-_/.:·]/.test(h[direct - 1])
    return 100 + needle.length * 4 + (atWord ? 30 : 0) - direct * 0.5
  }
  let score = 0
  let hi = 0
  let prev = -2
  for (let ni = 0; ni < needle.length; ni++) {
    const c = needle[ni]
    let found = -1
    for (let j = hi; j < h.length; j++) {
      if (h[j] === c) {
        found = j
        break
      }
    }
    if (found < 0) return -1
    let s = 1
    if (found === prev + 1) s += 5
    if (found === 0 || /[\s\-_/.:·]/.test(h[found - 1])) s += 8
    score += s - Math.min(3, (found - hi) * 0.1)
    prev = found
    hi = found + 1
  }
  return score
}

function scoreCommand(tokens: string[], cmd: PaletteCommand): number {
  let total = 0
  for (const tok of tokens) {
    const l = fuzzy(tok, cmd.label)
    const k = cmd.keywords ? fuzzy(tok, cmd.keywords) : -1
    const g = fuzzy(tok, cmd.group)
    const best = Math.max(l >= 0 ? l * 1.0 : -1, k >= 0 ? k * 0.7 : -1, g >= 0 ? g * 0.5 : -1)
    if (best < 0) return -1
    total += best
  }
  return total
}

export function CommandPalette({
  open,
  onClose,
  commands,
}: {
  open: boolean
  onClose: () => void
  commands: PaletteCommand[]
}): React.JSX.Element | null {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    setQuery('')
    setActive(0)
    const id = requestAnimationFrame(() => inputRef.current?.focus())
    return () => cancelAnimationFrame(id)
  }, [open])

  const groups = useMemo(() => {
    const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
    let list: PaletteCommand[]
    if (!tokens.length) {
      list = commands.slice(0, LIMIT)
    } else {
      list = commands
        .map((c, i) => ({ c, i, s: scoreCommand(tokens, c) }))
        .filter((x) => x.s >= 0)
        .sort((a, b) => b.s - a.s || a.i - b.i)
        .slice(0, LIMIT)
        .map((x) => x.c)
    }
    const order: string[] = []
    const byGroup = new Map<string, PaletteCommand[]>()
    for (const c of list) {
      let arr = byGroup.get(c.group)
      if (!arr) {
        arr = []
        byGroup.set(c.group, arr)
        order.push(c.group)
      }
      arr.push(c)
    }
    return order.map((g) => ({ group: g, items: byGroup.get(g) ?? [] }))
  }, [commands, query])

  const flat = useMemo(() => groups.flatMap((g) => g.items), [groups])

  useEffect(() => {
    setActive(0)
  }, [query])

  useEffect(() => {
    if (!open) return
    const el = listRef.current?.querySelector<HTMLElement>(`[data-idx="${active}"]`)
    el?.scrollIntoView({ block: 'nearest' })
  }, [active, open])

  if (!open) return null

  const runAt = (idx: number) => {
    const cmd = flat[idx]
    if (!cmd) return
    cmd.run()
    onClose()
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    e.stopPropagation()
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      if (flat.length) setActive((a) => (a + 1) % flat.length)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      if (flat.length) setActive((a) => (a - 1 + flat.length) % flat.length)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      runAt(active)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      onClose()
    }
  }

  let idx = -1
  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-black/55 backdrop-blur-xs px-4 pt-[14vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      onKeyDown={onKeyDown}
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <div className="w-full max-w-xl rounded-xl bg-[var(--bg-elevated)] border border-[var(--border-strong)] shadow-2xl overflow-hidden flex flex-col max-h-[64vh]">
        <div className="flex items-center gap-2.5 px-3.5 h-11 border-b border-[var(--border)]">
          <Search className="w-4 h-4 text-[var(--fg-faint)] shrink-0" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Type a command…"
            className="flex-1 bg-transparent text-[13px] text-[var(--fg)] placeholder:text-[var(--fg-faint)] focus:outline-none"
            role="combobox"
            aria-expanded="true"
            aria-controls="tt-palette-list"
            aria-activedescendant={flat[active] ? `tt-palette-${flat[active].id}` : undefined}
            spellCheck={false}
            autoComplete="off"
          />
          <kbd className="text-[10px] font-mono text-[var(--fg-faint)] border border-[var(--border)] rounded px-1 py-0.5">Esc</kbd>
        </div>
        <div ref={listRef} id="tt-palette-list" role="listbox" className="overflow-y-auto py-1.5">
          {flat.length === 0 && (
            <div className="px-4 py-8 text-center text-xs text-[var(--fg-faint)]">No matching commands</div>
          )}
          {groups.map((g) => (
            <div key={g.group} className="pb-1">
              <div className="px-3.5 pt-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--fg-faint)]">
                {g.group}
              </div>
              {g.items.map((cmd) => {
                idx += 1
                const i = idx
                const isActive = i === active
                return (
                  <div
                    key={cmd.id}
                    id={`tt-palette-${cmd.id}`}
                    data-idx={i}
                    role="option"
                    aria-selected={isActive}
                    onMouseMove={() => {
                      if (active !== i) setActive(i)
                    }}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => runAt(i)}
                    className={cn(
                      'mx-1.5 px-2 h-8 rounded-md flex items-center gap-2.5 cursor-pointer text-xs',
                      isActive ? 'bg-[var(--accent-soft)] text-[var(--fg)]' : 'text-[var(--fg-muted)]',
                    )}
                  >
                    <span
                      className={cn(
                        'w-4 h-4 shrink-0 flex items-center justify-center [&>svg]:w-3.5 [&>svg]:h-3.5',
                        isActive ? 'text-[var(--accent)]' : 'text-[var(--fg-faint)]',
                      )}
                    >
                      {cmd.icon}
                    </span>
                    <span className="flex-1 truncate">{cmd.label}</span>
                    {cmd.hint && (
                      <span className="shrink-0 text-[10px] font-mono text-[var(--fg-faint)]">{cmd.hint}</span>
                    )}
                  </div>
                )
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
