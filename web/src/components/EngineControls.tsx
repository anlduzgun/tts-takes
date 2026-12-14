import React, { useMemo, useState } from 'react'
import { voiceChoices } from '@/lib/voiceChoices'
import type { HubEngine, RefClip } from '@/types'
import { Input, Select, Textarea } from './ui'

interface Props {
  engine: HubEngine
  settings: Record<string, unknown>
  onChange: (next: Record<string, unknown>) => void
  refs?: RefClip[]
  engines?: HubEngine[]
  compact?: boolean
}

const STYLE_CHIPS = [
  'Calm, warm science documentary narrator, unhurried pace',
  'Curious and engaging storyteller, light lift on key revelations',
  'Crisp, authoritative explainer tone, clear diction',
  'Intimate, reflective whisper-close narration',
]

export function EngineControls({ engine, settings, onChange, refs = [], engines = [], compact = false }: Props) {
  const [voiceFilter, setVoiceFilter] = useState('')
  const controls = Object.entries(engine.controls || {})

  const filteredVoices = useMemo(() => {
    const q = voiceFilter.trim().toLowerCase()
    if (!q) return engine.voices
    return engine.voices.filter(
      (v) => v.toLowerCase().includes(q) || (engine.voice_meta?.[v] || '').toLowerCase().includes(q),
    )
  }, [engine.voices, engine.voice_meta, voiceFilter])

  const setVal = (key: string, val: unknown) => {
    onChange({ ...settings, [key]: val })
  }

  return (
    <div className={compact ? 'space-y-3' : 'space-y-4'}>
      {controls.map(([key, ctrl]) => {
        const val = settings[key] ?? engine.defaults?.[key] ?? ''
        if (ctrl.kind === 'voice') {
          return (
            <div key={key} className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <label className="text-xs font-medium text-[var(--fg)] capitalize">{key}</label>
                {engine.voices.length > 8 && (
                  <input
                    placeholder="Filter voices..."
                    value={voiceFilter}
                    onChange={(e) => setVoiceFilter(e.target.value)}
                    className="h-6 w-36 px-2 text-[11px] rounded bg-[var(--bg)] border border-[var(--border)] text-[var(--fg)] focus:outline-none focus:border-[var(--accent)]"
                  />
                )}
              </div>
              {engine.voices.length > 0 ? (
                <Select value={String(val || '')} onChange={(e) => setVal(key, e.target.value)} className="w-full">
                  {filteredVoices.map((v) => (
                    <option key={v} value={v}>
                      {v}
                      {engine.voice_meta?.[v] ? ` — ${engine.voice_meta[v]}` : ''}
                    </option>
                  ))}
                  {val && !engine.voices.includes(String(val)) && <option value={String(val)}>{String(val)}</option>}
                </Select>
              ) : (
                <Input value={String(val || '')} onChange={(e) => setVal(key, e.target.value)} placeholder="Voice name or blend" />
              )}
              {ctrl.help && !compact && <p className="text-[11px] text-[var(--fg-muted)]">{ctrl.help}</p>}
            </div>
          )
        }

        if (ctrl.kind === 'range') {
          const num = typeof val === 'number' ? val : Number(val ?? ctrl.min ?? 0)
          return (
            <div key={key} className="space-y-1">
              <div className="flex items-center justify-between">
                <label className="text-xs font-medium text-[var(--fg)]">{key.replace(/_/g, ' ')}</label>
                <span className="font-mono text-xs tabular-nums text-[var(--accent)]">{num}</span>
              </div>
              <input
                type="range"
                min={ctrl.min ?? 0}
                max={ctrl.max ?? 2}
                step={ctrl.step ?? 0.05}
                value={num}
                onChange={(e) => setVal(key, parseFloat(e.target.value))}
                className="w-full accent-[var(--accent)] cursor-pointer"
              />
              {ctrl.help && !compact && <p className="text-[11px] text-[var(--fg-muted)]">{ctrl.help}</p>}
            </div>
          )
        }

        if (ctrl.kind === 'choice') {
          return (
            <div key={key} className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">{key.replace(/_/g, ' ')}</label>
              <Select
                value={val == null ? '' : String(val)}
                onChange={(e) => setVal(key, e.target.value === '' ? null : e.target.value)}
                className="w-full"
              >
                {(ctrl.options || []).map((opt, idx) => (
                  <option key={idx} value={opt ?? ''}>
                    {opt == null || opt === '' ? '(auto / default)' : opt}
                  </option>
                ))}
              </Select>
              {ctrl.help && !compact && <p className="text-[11px] text-[var(--fg-muted)]">{ctrl.help}</p>}
            </div>
          )
        }

        if (ctrl.kind === 'ref') {
          const choices = voiceChoices(engine, refs, engines)
          const groups = Array.from(new Set(choices.map(c => c.group).filter(Boolean)))
          return (
            <div key={key} className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Voice</label>
              <Select
                aria-label="Voice"
                value={val == null ? '' : String(val)}
                onChange={(e) => setVal(key, e.target.value || null)}
                className="w-full"
              >
                <option value="">Built-in voice</option>
                {groups.map(group => (
                  <optgroup key={group} label={group}>
                    {choices.filter(c => c.group === group).map(c => (
                      <option key={c.value} value={c.value}>{c.label}</option>
                    ))}
                  </optgroup>
                ))}
                {val && !choices.some(c => c.value === val) && <option value={String(val)}>{String(val)}</option>}
              </Select>
              <Input
                aria-label="Custom reference"
                value={val == null ? '' : String(val)}
                onChange={(e) => setVal(key, e.target.value || null)}
                placeholder='Or type e.g. "kokoro:am_onyx@0.85" or "refs/host.wav"'
                className="font-mono mt-1"
              />
              {ctrl.help && !compact && <p className="text-[11px] text-[var(--fg-muted)]">{ctrl.help}</p>}
            </div>
          )
        }

        // Default text / style_prompt
        return (
          <div key={key} className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">
              {key === 'style_prompt' ? 'Style & Direction Prompt' : key.replace(/_/g, ' ')}
            </label>
            <Textarea
              rows={key === 'style_prompt' ? 2 : 1}
              value={String(val || '')}
              onChange={(e) => setVal(key, e.target.value)}
              placeholder={ctrl.help || ''}
            />
            {key === 'style_prompt' && (
              <div className="flex flex-wrap gap-1">
                {STYLE_CHIPS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() => setVal(key, chip)}
                    className="text-[10px] px-2 py-0.5 rounded-full bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)] text-[var(--fg-muted)] hover:text-[var(--fg)] border border-[var(--border)] transition-colors cursor-pointer"
                  >
                    {chip.slice(0, 34)}…
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
