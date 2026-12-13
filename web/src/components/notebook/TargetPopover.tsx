import React, { useEffect, useMemo, useRef, useState } from 'react'
import { BookmarkCheck, Check, Layers, Sparkles, X } from 'lucide-react'
import type { HubEngine, Preset, RefClip, SynthTarget } from '@/types'
import { EngineControls } from '@/components/EngineControls'
import { Button, Input, Select, cn } from '@/components/ui'

export function newTargetId(): string {
  return `t_${Math.random().toString(16).slice(2, 10)}`
}

function autoLabel(engine: string, settings: Record<string, unknown>): string {
  return `${engine}${settings.voice ? ` · ${settings.voice}` : ''}`
}

export interface TargetPopoverProps {
  engines: HubEngine[]
  /** First choice for a new target. */
  defaultEngine?: string
  presets: Preset[]
  refs?: RefClip[]
  /** Editing an existing target (single tab only). */
  editTarget?: SynthTarget | null
  /** Save targets. For edit, `targets` has exactly one item with the same id. `run` = ⌘↵ / "Save & Run". */
  onSave: (targets: SynthTarget[], opts: { run: boolean }) => void
  onClose: () => void
}

type Tab = 'single' | 'sweep'

/** Anchored, non-modal popover for adding/editing synth targets (with voice/control sweeps and presets). */
export function TargetPopover({ engines, defaultEngine, presets, refs, editTarget, onSave, onClose }: TargetPopoverProps) {
  const rootRef = useRef<HTMLDivElement>(null)
  const initialEngine =
    editTarget?.engine || (defaultEngine && engines.some((e) => e.name === defaultEngine) ? defaultEngine : engines[0]?.name) || ''
  const [tab, setTab] = useState<Tab>('single')
  const [engine, setEngine] = useState(initialEngine)
  const engObj = engines.find((e) => e.name === engine)
  const [settings, setSettings] = useState<Record<string, unknown>>(() => {
    const eng = engines.find((e) => e.name === initialEngine)
    return { ...(eng?.defaults || {}), ...(editTarget?.settings || {}) }
  })
  const [label, setLabel] = useState(editTarget?.label || autoLabel(initialEngine, settings))
  const [labelEdited, setLabelEdited] = useState(Boolean(editTarget && editTarget.label !== autoLabel(initialEngine, settings)))
  const [seed, setSeed] = useState(editTarget?.seed != null ? String(editTarget.seed) : '7')

  // Sweep state
  const [sweepMode, setSweepMode] = useState<'voices' | 'control'>('voices')
  const [sweepVoices, setSweepVoices] = useState<string[]>([])
  const [voiceFilter, setVoiceFilter] = useState('')
  const rangeKeys = useMemo(
    () => Object.entries(engObj?.controls || {}).filter(([, c]) => c.kind === 'range').map(([k]) => k),
    [engObj],
  )
  const [sweepKey, setSweepKey] = useState<string>('')
  const [sweepValues, setSweepValues] = useState('')

  useEffect(() => {
    if (!sweepKey || (!rangeKeys.includes(sweepKey) && sweepKey !== 'seed')) setSweepKey(rangeKeys[0] || 'seed')
  }, [rangeKeys, sweepKey])

  // Auto-label follows the voice unless the user typed their own.
  useEffect(() => {
    if (!labelEdited) setLabel(autoLabel(engine, settings))
  }, [engine, settings, labelEdited])

  // Esc / outside click closes.
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      const t = e.target as HTMLElement | null
      // The anchor (targets bar) handles its own toggling / switching.
      if (t?.closest?.('[data-popover-anchor]')) return
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) onClose()
    }
    const t = window.setTimeout(() => document.addEventListener('mousedown', onDown), 0)
    return () => {
      window.clearTimeout(t)
      document.removeEventListener('mousedown', onDown)
    }
  }, [onClose])

  useEffect(() => {
    rootRef.current?.focus({ preventScroll: true })
  }, [])

  const seedCapable = Boolean(engObj?.capabilities?.seed)
  const seedNum = seedCapable ? parseInt(seed, 10) || 7 : 0

  const changeEngine = (next: string) => {
    setEngine(next)
    const eng = engines.find((x) => x.name === next)
    if (eng) setSettings({ ...eng.defaults })
    setSweepVoices([])
  }

  const buildSingle = (): SynthTarget => ({
    id: editTarget?.id || newTargetId(),
    label: label.trim() || autoLabel(engine, settings),
    engine,
    settings,
    seed: seedNum,
    ...(editTarget?.emphasis ? { emphasis: editTarget.emphasis } : {}),
    ...(editTarget?.phonemes !== undefined ? { phonemes: editTarget.phonemes } : {}),
  })

  const sweepTargets = useMemo((): SynthTarget[] => {
    if (!engObj) return []
    if (sweepMode === 'voices') {
      return sweepVoices.map((v) => ({
        id: newTargetId(),
        label: `${engine} · ${v}`,
        engine,
        settings: { ...settings, voice: v },
        seed: seedNum,
      }))
    }
    const vals = sweepValues
      .split(/[,\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
      .map(Number)
      .filter((n) => Number.isFinite(n))
    const uniq = Array.from(new Set(vals))
    return uniq.map((n) =>
      sweepKey === 'seed'
        ? { id: newTargetId(), label: `${autoLabel(engine, settings)} · seed ${n}`, engine, settings, seed: Math.round(n) }
        : {
            id: newTargetId(),
            label: `${autoLabel(engine, settings)} · ${sweepKey.replace(/_/g, ' ')} ${n}`,
            engine,
            settings: { ...settings, [sweepKey]: n },
            seed: seedNum,
          },
    )
  }, [engObj, sweepMode, sweepVoices, sweepValues, sweepKey, engine, settings, seedNum])

  const save = (run: boolean) => {
    if (!engine) return
    if (tab === 'single') onSave([buildSingle()], { run })
    else if (sweepTargets.length) onSave(sweepTargets, { run })
  }

  const filteredVoices = useMemo(() => {
    const q = voiceFilter.trim().toLowerCase()
    const all = engObj?.voices || []
    if (!q) return all
    return all.filter((v) => v.toLowerCase().includes(q) || (engObj?.voice_meta?.[v] || '').toLowerCase().includes(q))
  }, [engObj, voiceFilter])

  const rangeHint = (() => {
    const c = engObj?.controls?.[sweepKey]
    if (!c || c.kind !== 'range') return sweepKey === 'seed' ? 'e.g. 7, 42, 1234' : ''
    const cur = Number(settings[sweepKey] ?? c.min ?? 1)
    const st = c.step ?? 0.05
    const r = (n: number) => Math.round(n * 1000) / 1000
    return `e.g. ${r(cur - 2 * st)}, ${r(cur)}, ${r(cur + 2 * st)}  (range ${c.min ?? 0}–${c.max ?? 2})`
  })()

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      onKeyDown={(e) => {
        e.stopPropagation()
        if (e.key === 'Escape') {
          e.preventDefault()
          onClose()
        } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault()
          save(true)
        }
      }}
      className="absolute left-0 top-full mt-1.5 z-30 w-[min(640px,calc(100vw-3rem))] rounded-xl bg-[var(--bg-elevated)] border border-[var(--border-strong)] shadow-2xl outline-none"
    >
      <div className="flex items-center gap-1 px-3 pt-2.5">
        {(['single', 'sweep'] as Tab[])
          .filter((t) => !(editTarget && t === 'sweep'))
          .map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              className={cn(
                'h-6.5 px-2.5 rounded-md text-xs font-medium cursor-pointer',
                tab === t ? 'bg-[var(--accent-soft)] text-[var(--accent)]' : 'text-[var(--fg-muted)] hover:text-[var(--fg)]',
              )}
            >
              {t === 'single' ? (editTarget ? 'Edit target' : 'Target') : 'Voice Sweep'}
            </button>
          ))}
        <button
          type="button"
          onClick={onClose}
          className="ml-auto p-1 rounded text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          title="Close (Esc)"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="p-3 space-y-3 max-h-[60vh] overflow-y-auto">
        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-[11px] text-[var(--fg-muted)]">Engine</span>
            <Select className="w-full h-7.5" value={engine} onChange={(e) => changeEngine(e.target.value)}>
              {engines.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.title} (
                  {e.provider_type === 'cloud'
                    ? e.auth_status?.configured
                      ? 'cloud · ready'
                      : 'cloud · needs key'
                    : e.installed
                      ? 'local · installed'
                      : 'local · not installed'}
                  )
                </option>
              ))}
            </Select>
          </label>
          {tab === 'single' ? (
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">
                Label {labelEdited ? '' : <span className="text-[var(--fg-faint)]">(auto)</span>}
              </span>
              <Input
                className="h-7.5"
                value={label}
                onChange={(e) => {
                  setLabel(e.target.value)
                  setLabelEdited(e.target.value.trim() !== '')
                }}
              />
            </label>
          ) : (
            <div className="space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">Sweep</span>
              <div className="flex gap-1">
                {(['voices', 'control'] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setSweepMode(m)}
                    className={cn(
                      'h-7.5 px-2.5 rounded-lg text-xs cursor-pointer border',
                      sweepMode === m
                        ? 'border-[var(--accent)] text-[var(--accent)] bg-[var(--accent-soft)]'
                        : 'border-[var(--border)] text-[var(--fg-muted)] hover:text-[var(--fg)]',
                    )}
                  >
                    {m === 'voices' ? 'Several voices' : 'A control'}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {tab === 'single' && engObj && (
          <>
            <EngineControls engine={engObj} settings={settings} onChange={setSettings} refs={refs} compact />
            {seedCapable && (
              <label className="flex items-center gap-2">
                <span className="text-[11px] text-[var(--fg-muted)]">Seed</span>
                <Input
                  value={seed}
                  onChange={(e) => setSeed(e.target.value.replace(/[^\d]/g, ''))}
                  className="font-mono w-28 h-7"
                />
              </label>
            )}
          </>
        )}

        {tab === 'sweep' && engObj && sweepMode === 'voices' && (
          <div className="space-y-1.5">
            <div className="flex items-center gap-2">
              <span className="text-[11px] text-[var(--fg-muted)]">
                {sweepVoices.length} of {engObj.voices.length} voices
              </span>
              <input
                placeholder="Filter…"
                value={voiceFilter}
                onChange={(e) => setVoiceFilter(e.target.value)}
                className="ml-auto h-6 w-36 px-2 text-[11px] rounded bg-[var(--bg)] border border-[var(--border)] text-[var(--fg)] focus:outline-none focus:border-[var(--accent)]"
              />
              {sweepVoices.length > 0 && (
                <button
                  type="button"
                  className="text-[11px] text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer"
                  onClick={() => setSweepVoices([])}
                >
                  Clear
                </button>
              )}
            </div>
            {engObj.voices.length === 0 ? (
              <div className="text-[11px] text-[var(--fg-muted)]">This engine has no voice list — sweep a control instead.</div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-0.5 max-h-48 overflow-y-auto">
                {filteredVoices.map((v) => {
                  const on = sweepVoices.includes(v)
                  return (
                    <label
                      key={v}
                      className={cn(
                        'flex items-center gap-1.5 px-1.5 py-1 rounded text-[11px] cursor-pointer',
                        on ? 'bg-[var(--accent-soft)] text-[var(--fg)]' : 'hover:bg-[var(--bg-subtle)] text-[var(--fg-muted)]',
                      )}
                      title={engObj.voice_meta?.[v] || v}
                    >
                      <input
                        type="checkbox"
                        checked={on}
                        onChange={() => setSweepVoices((p) => (on ? p.filter((x) => x !== v) : [...p, v]))}
                        className="accent-[var(--accent)]"
                      />
                      <span className="font-mono truncate">{v}</span>
                    </label>
                  )
                })}
              </div>
            )}
          </div>
        )}

        {tab === 'sweep' && engObj && sweepMode === 'control' && (
          <div className="flex flex-wrap items-end gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">Control</span>
              <Select className="h-7.5" value={sweepKey} onChange={(e) => setSweepKey(e.target.value)}>
                {rangeKeys.map((k) => (
                  <option key={k} value={k}>
                    {k.replace(/_/g, ' ')}
                  </option>
                ))}
                {seedCapable && <option value="seed">seed</option>}
              </Select>
            </label>
            <label className="flex-1 min-w-[220px] space-y-1">
              <span className="text-[11px] text-[var(--fg-muted)]">Values (comma separated)</span>
              <Input
                className="h-7.5 font-mono"
                value={sweepValues}
                onChange={(e) => setSweepValues(e.target.value)}
                placeholder={rangeHint}
              />
            </label>
            <div className="w-full text-[11px] text-[var(--fg-faint)]">
              Other settings come from the engine defaults{settings.voice ? ` (voice ${String(settings.voice)})` : ''}.
            </div>
          </div>
        )}

        {tab === 'sweep' && sweepTargets.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {sweepTargets.map((t) => (
              <span key={t.id} className="px-1.5 rounded bg-[var(--bg-subtle)] text-[10px] font-mono text-[var(--fg-muted)] leading-[18px]">
                {t.label}
              </span>
            ))}
          </div>
        )}

        {!editTarget && presets.length > 0 && (
          <div className="pt-2 space-y-1.5">
            <div className="text-[11px] font-medium text-[var(--fg-muted)] flex items-center gap-1">
              <BookmarkCheck className="w-3 h-3" /> From Global Presets
            </div>
            <div className="flex flex-wrap gap-1">
              {presets.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={(e) =>
                    onSave(
                      [{ id: newTargetId(), label: p.name, engine: p.engine, settings: { ...p.settings }, seed: p.seed }],
                      { run: e.metaKey || e.ctrlKey },
                    )
                  }
                  title={`${p.engine}${p.description ? ` — ${p.description}` : ''} (⌘-click: add & run)`}
                  className="inline-flex items-center gap-1.5 h-6 px-2 rounded-md bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)] text-[11px] text-[var(--fg)] cursor-pointer"
                >
                  <span
                    className={cn(
                      'w-1.5 h-1.5 rounded-full',
                      p.provider_type === 'cloud' ? 'bg-[var(--cloud)]' : 'bg-[var(--local)]',
                    )}
                  />
                  {p.name}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="flex items-center justify-end gap-2 px-3 py-2 border-t border-[var(--border)]">
        <span className="mr-auto text-[11px] text-[var(--fg-faint)]">⌘↵ save &amp; run · Esc close</span>
        <Button size="xs" variant="ghost" onClick={() => save(true)} disabled={tab === 'sweep' && sweepTargets.length === 0}>
          <Sparkles className="w-3 h-3" /> Save &amp; Run
        </Button>
        <Button size="xs" variant="primary" onClick={() => save(false)} disabled={tab === 'sweep' && sweepTargets.length === 0}>
          {tab === 'single' ? (
            <>
              <Check className="w-3 h-3" /> {editTarget ? 'Save Target' : 'Add Target'}
            </>
          ) : (
            <>
              <Layers className="w-3 h-3" /> Add {sweepTargets.length} Target{sweepTargets.length === 1 ? '' : 's'}
            </>
          )}
        </Button>
      </div>
    </div>
  )
}
