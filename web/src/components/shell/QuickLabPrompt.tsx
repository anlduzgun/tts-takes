import React, { useState } from 'react'
import { AudioWaveform, CornerDownLeft } from 'lucide-react'
import { api } from '@/lib/api'
import type { ScratchRunResult } from '@/types'
import { Button, Kbd, cn } from '@/components/ui'

interface Props {
  /** Number of engines that can synthesize right now (0 → disabled with a hint). */
  readyCount: number
  readyNames?: string[]
  onLaunched: (res: ScratchRunResult) => void
  onError: (msg: string) => void
}

/** Home hero: type one line and hear it across every ready engine (Quick Lab scratch project). */
export function QuickLabPrompt({ readyCount, readyNames = [], onLaunched, onError }: Props) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const disabled = readyCount === 0

  const submit = async () => {
    const t = text.trim()
    if (!t || busy || disabled) return
    setBusy(true)
    try {
      const res = await api.scratchRun(t)
      setText('')
      onLaunched(res)
    } catch (e) {
      onError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className={cn(
        'rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border)] p-1.5 transition-colors',
        !disabled && 'focus-within:border-[var(--accent)]/60',
      )}
    >
      <textarea
        rows={3}
        value={text}
        disabled={disabled || busy}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.shiftKey || e.metaKey || e.ctrlKey)) {
            e.preventDefault()
            void submit()
          }
        }}
        placeholder={
          disabled
            ? 'Connect Gemini TTS or install Kokoro below, then type a line here to hear it.'
            : 'Type a line, press ⇧↵ to hear it across every ready engine'
        }
        className="w-full resize-none bg-transparent px-3.5 pt-3 pb-1 text-[15px] leading-relaxed text-[var(--fg)] placeholder:text-[var(--fg-faint)] focus:outline-none disabled:cursor-not-allowed"
      />
      <div className="flex items-center justify-between gap-3 px-2.5 pb-1.5">
        <div className="text-[11px] text-[var(--fg-faint)] truncate">
          {disabled ? (
            'No engine is ready yet'
          ) : (
            <>
              <span className="font-mono tabular-nums">{readyCount}</span> ready engine{readyCount === 1 ? '' : 's'}
              {readyNames.length > 0 && <span className="text-[var(--fg-muted)]"> · {readyNames.join(', ')}</span>}
              <span> · saved to Quick Lab</span>
            </>
          )}
        </div>
        <Button variant="primary" size="sm" disabled={disabled || busy || !text.trim()} onClick={() => void submit()}>
          <AudioWaveform className="w-3.5 h-3.5" />
          {busy ? 'Starting…' : 'Hear it'}
          <Kbd className="bg-white/20 text-white shadow-none">
            ⇧<CornerDownLeft className="w-2.5 h-2.5" />
          </Kbd>
        </Button>
      </div>
    </div>
  )
}
