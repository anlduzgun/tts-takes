import { useState } from 'react'
import { AudioWaveform, Check, Cloud } from 'lucide-react'
import { quickLabEngines } from '@/lib/engineState'
import { api } from '@/lib/api'
import type { HubEngine, ScratchRunResult } from '@/types'
import { Button, cn } from '@/components/ui'

interface Props {
  onOpenHub: () => void
  engines: HubEngine[]
  onLaunched: (res: ScratchRunResult) => void
  onError: (msg: string) => void
}

/** Home hero: type one line and hear it with the selected engines (Quick Lab scratch project). */
export function QuickLabPrompt({ engines, onOpenHub, onLaunched, onError }: Props) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [choices, setChoices] = useState<Record<string, boolean>>({})
  const selected = quickLabEngines(engines, choices)

  const submit = async () => {
    const t = text.trim()
    if (!t || busy || !selected.length) return
    setBusy(true)
    try {
      const res = await api.scratchRun(t, selected.map(e => e.name))
      setText('')
      onLaunched(res)
    } catch (e) {
      onError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!engines.length) return null
  return (
    <div className="rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border)] p-2.5 shadow-xs transition-colors focus-within:ring-2 focus-within:ring-[var(--accent-soft)]">
      <textarea
        rows={3}
        value={text}
        disabled={busy}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.shiftKey || e.metaKey || e.ctrlKey)) {
            e.preventDefault()
            void submit()
          }
        }}
        aria-label="Quick Lab text"
        placeholder="What would you like to hear?"
        className="w-full resize-none bg-transparent px-4 py-3 text-xl leading-relaxed text-[var(--fg)] placeholder:text-[var(--fg-faint)] focus:outline-none"
      />
      <div className="flex flex-wrap items-center gap-2 px-2 pb-2">
        {engines.map(e => {
          const cloud = e.provider_type === 'cloud'
          const ready = !cloud || e.auth_status?.consent
          const active = selected.includes(e)
          return (
            <button type="button" key={e.name} aria-pressed={active} disabled={busy}
              title={!ready ? 'Allow cloud use in Model Hub first' : cloud ? 'Send this line to ' + e.title : 'Use ' + e.title + ' locally'}
              onClick={() => !ready ? onOpenHub() : setChoices(prev => ({ ...prev, [e.name]: !active }))}
              className={cn('inline-flex items-center gap-1.5 rounded-full h-8 px-3 text-xs font-medium cursor-pointer disabled:opacity-50',
                active ? 'bg-[var(--accent-soft)] text-[var(--accent)]' : 'bg-[var(--bg-subtle)] text-[var(--fg-muted)]')}>
              {active && <Check size={13} />}{cloud && <Cloud size={14} />}
              {e.title.replace(/\s*\(.*\)$/, '')}{!ready && ' · Set up'}
            </button>
          )
        })}
        <Button variant="primary" size="md" className="ml-auto" disabled={busy || !text.trim() || !selected.length}
          title="Hear the selected voices and save to Quick Lab (Shift+Enter)" onClick={() => void submit()}>
          <AudioWaveform size={16} />
          {busy ? 'Starting…' : 'Hear it'}
        </Button>
      </div>
    </div>
  )
}
