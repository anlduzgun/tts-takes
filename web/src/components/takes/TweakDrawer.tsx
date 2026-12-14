import { shortcut } from '@/lib/shortcuts'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Dices, Loader2, Wand2, X } from 'lucide-react'
import type { HubEngine, RefClip } from '@/types'
import { EngineControls } from '@/components/EngineControls'
import { Button, Input, Select, Textarea, cn } from '@/components/ui'
import { isTypingTarget } from '@/lib/appEvents'
import { computeDiffChips, randomSeed, type TakeDiffSource } from './diffChips'

export interface TweakValues {
  engine: string
  settings: Record<string, unknown>
  /** null = let the engine pick a random seed. */
  seed: number | null
  text: string
  label: string
  note: string
}

export interface TweakDrawerProps {
  /** Engines offered in the engine select (usually the runnable ones). */
  engines: HubEngine[]
  initial: {
    engine: string
    settings: Record<string, unknown>
    seed?: number | null
    text: string
    label?: string
  }
  /** What the live diff preview compares against (usually the take being tweaked). */
  parent?: TakeDiffSource
  /** Reference clips for EngineControls' `ref` control. */
  refs?: RefClip[]
  /** Called on Generate / ⌘↵. The drawer shows a busy state until it settles; the caller closes it. */
  onGenerate: (values: TweakValues) => Promise<void>
  onClose: () => void
  /** Show the label + note inputs (default true). */
  showLabel?: boolean
  className?: string
}

/**
 * Inline (non-modal) drawer rendered beneath a take row: engine, voice/style/sliders,
 * text override, seed + re-roll, live diff chips vs parent, Generate (⌘↵), Cancel (Esc).
 * Key events inside the drawer don't propagate to window-level view shortcuts.
 */
export function TweakDrawer({
  engines,
  initial,
  parent,
  refs,
  onGenerate,
  onClose,
  showLabel = true,
  className,
}: TweakDrawerProps) {
  const [engine, setEngine] = useState(initial.engine)
  const [settings, setSettings] = useState<Record<string, unknown>>(() => {
    const eng = engines.find((e) => e.name === initial.engine)
    return { ...(eng?.defaults || {}), ...initial.settings }
  })
  const [seed, setSeed] = useState(initial.seed != null ? String(initial.seed) : '')
  const [text, setText] = useState(initial.text)
  const [label, setLabel] = useState(initial.label || '')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)

  const engObj = engines.find((e) => e.name === engine)
  const seedCapable = engObj ? Boolean(engObj.capabilities?.seed) : true

  useEffect(() => {
    rootRef.current?.focus({ preventScroll: true })
    rootRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [])

  const parsedSeed = seed.trim() && /^\d+$/.test(seed.trim()) ? parseInt(seed.trim(), 10) : null

  const chips = useMemo(
    () =>
      parent
        ? computeDiffChips(parent, {
            engine,
            settings,
            seed: parsedSeed,
            text,
          })
        : [],
    [parent, engine, settings, parsedSeed, text],
  )

  const generate = async () => {
    if (busy || !text.trim()) return
    setBusy(true)
    try {
      await onGenerate({
        engine,
        settings,
        seed: seedCapable ? parsedSeed : null,
        text,
        label: label.trim(),
        note: note.trim(),
      })
    } finally {
      setBusy(false)
    }
  }

  const changeEngine = (next: string) => {
    setEngine(next)
    const eng = engines.find((x) => x.name === next)
    if (!eng) return
    const keepVoice = settings.voice && eng.voices.includes(String(settings.voice)) ? { voice: settings.voice } : {}
    setSettings({ ...eng.defaults, ...keepVoice })
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    // Keep view-level take shortcuts (J/K/S/H/F/R/A/1–9/↑↓/⇧B) and Esc from leaking out of the
    // drawer; App-level keys (Space, B, L, ⌘K, ?) still pass through.
    if (
      e.key === 'Escape' ||
      (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) ||
      /^(j|k|s|h|p|f|r|a|[1-9]|ArrowUp|ArrowDown)$/i.test(e.key) ||
      (e.shiftKey && (e.key === 'B' || e.key === 'b'))
    ) {
      e.stopPropagation()
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      onClose()
      return
    }
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      void generate()
      return
    }
    if (
      (e.key === 'r' || e.key === 'R') &&
      !e.metaKey &&
      !e.ctrlKey &&
      !e.altKey &&
      !isTypingTarget(e.target) &&
      seedCapable
    ) {
      e.preventDefault()
      setSeed(String(randomSeed()))
    }
  }

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      onKeyDown={onKeyDown}
      className={cn(
        'rounded-lg bg-[var(--bg-subtle)]/70 px-4 py-3 space-y-3 outline-none border-l-2 border-[var(--accent)]',
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="text-[13px] font-semibold text-[var(--fg)]">Tweak &amp; fork</div>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-hover)] cursor-pointer"
          title="Cancel (Esc)"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-x-5 gap-y-3">
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">Engine</span>
              <Select className="w-full h-7.5" value={engine} onChange={(e) => changeEngine(e.target.value)}>
                {engines.map((e) => (
                  <option key={e.name} value={e.name}>
                    {e.title} · {e.provider_type}
                  </option>
                ))}
                {!engines.some((e) => e.name === engine) && <option value={engine}>{engine}</option>}
              </Select>
            </label>
            {showLabel && (
              <label className="space-y-1">
                <span className="text-[11px] text-[var(--fg-muted)]">Label</span>
                <Input className="h-7.5" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="auto" />
              </label>
            )}
          </div>
          <label className="block space-y-1">
            <span className="text-[11px] text-[var(--fg-muted)]">Text override</span>
            <Textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} className="text-xs" />
          </label>
          <div className="flex items-end gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">Seed {seedCapable ? '(blank = random)' : '(not supported)'}</span>
              <Input
                className="h-7.5 w-32 font-mono"
                value={seed}
                disabled={!seedCapable}
                onChange={(e) => setSeed(e.target.value.replace(/[^\d]/g, ''))}
                placeholder="random"
              />
            </label>
            <Button
              size="xs"
              variant="secondary"
              disabled={!seedCapable}
              onClick={() => setSeed(String(randomSeed()))}
              title="Re-roll seed (R)"
            >
              <Dices className="w-3 h-3" /> Re-roll seed
            </Button>
            {showLabel && (
              <label className="flex-1 space-y-1">
                <span className="text-[11px] text-[var(--fg-muted)]">Why</span>
                <Input className="h-7.5" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. calmer end" />
              </label>
            )}
          </div>
        </div>
        <div className="min-w-0">
          {engObj ? (
            <EngineControls engine={engObj} settings={settings} onChange={setSettings} refs={refs} compact />
          ) : (
            <div className="text-[11px] text-[var(--fg-muted)]">Engine “{engine}” isn’t available here.</div>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <div className="flex flex-wrap items-center gap-1 flex-1 min-w-0">
          {parent && chips.length === 0 && (
            <span className="text-[11px] text-[var(--fg-faint)]">No changes yet — same recipe, new take.</span>
          )}
          {chips.map((c) => (
            <span
              key={c.key}
              className="px-1.5 rounded bg-[var(--accent-soft)] text-[10px] font-mono text-[var(--accent)] leading-[18px]"
            >
              {c.label}
            </span>
          ))}
        </div>
        <Button size="xs" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button size="xs" variant="primary" disabled={busy || !text.trim()} onClick={() => void generate()} title={`Generate (${shortcut('↵')})`}>
          {busy ? <Loader2 className="w-3 h-3 animate-spin" /> : <Wand2 className="w-3 h-3" />}
          Generate <span className="opacity-70 font-mono">{shortcut('↵')}</span>
        </Button>
      </div>
    </div>
  )
}
