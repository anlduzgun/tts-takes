import { useEffect, useState } from 'react'
import { Bot, MessageSquarePlus, Pencil, Play, Trash2 } from 'lucide-react'
import type { ActiveTrack, ReviewSource } from '@/types'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { formatAgentLabel, isAgentAuthor } from '@/lib/agentBrief'
import { type AppEventMap, emitApp, onApp } from '@/lib/appEvents'
import { api } from '@/lib/api'
import { formatTime } from '@/components/InteractiveWaveform'
import { Button, Input, Modal, Textarea } from '@/components/ui'

type Draft = AppEventMap['tts:region-note']

export function AddRegionNote({ track, start, end, compact }: { track: ActiveTrack; start: number; end: number; compact?: boolean }) {
  if (!track.review) return null
  return (
    <Button
      size="xs"
      variant={compact ? 'ghost' : 'primary'}
      aria-label={compact ? 'Add a note to the selected range' : undefined}
      title="Write a note about this selection (N)"
      onClick={() => emitApp('tts:region-note', { track, range: { start_s: start, end_s: end, text: '' } })}
    >
      <MessageSquarePlus size={14} />{!compact && 'Add note'}
    </Button>
  )
}

export function RegionNotes({ track, expanded, marker }: { track: ActiveTrack; expanded: boolean; marker: string | null }) {
  const start = useAudioSelector((s) => s.track?.id === track.id ? s.loopStart : null)
  const end = useAudioSelector((s) => s.track?.id === track.id ? s.loopEnd : null)
  const selected = start !== null && end !== null
  if (!selected && (!expanded || !track.regions?.length)) return null
  return (
    <div className="space-y-1 mt-1 mb-1 text-xs">
      {selected && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono tabular-nums text-[var(--fg-muted)]">{formatTime(start)} – {formatTime(end)}</span>
          <AddRegionNote track={track} start={start} end={end} />
          <Button size="xs" variant="ghost" title="Clear selection (Esc)" onClick={audioEngine.clearLoop}>Clear</Button>
        </div>
      )}
      {expanded && track.regions?.map((r) => (
        <div className={'flex flex-wrap items-start gap-2 rounded-md px-1 ' + (r.id === marker ? 'bg-[var(--warn-soft)]' : '')} key={r.id}>
          <button
            className="flex shrink-0 items-center gap-1 h-6 px-1.5 bg-[var(--warn-soft)] rounded text-[var(--warn)] font-mono text-[11px] cursor-pointer hover:brightness-110"
            onClick={() => audioEngine.selectRange(track, r.start_s, r.end_s)}
            title="Play this range on repeat"
          >
            <Play size={11} /> {formatTime(r.start_s)}–{formatTime(r.end_s)}
          </button>
          {r.by && isAgentAuthor(r.by) && (
            <span
              title={`Note by ${formatAgentLabel(r.by)} (agent)`}
              className="shrink-0 mt-1 inline-flex items-center gap-0.5 px-1 rounded text-[10px] font-medium leading-4 bg-[var(--accent-soft)] text-[var(--accent)]"
            >
              <Bot size={10} aria-hidden /> {formatAgentLabel(r.by)}
            </span>
          )}
          <button
            className="inline-flex flex-1 basis-32 items-start gap-2 min-w-0 py-1 text-left text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer"
            onClick={() => emitApp('tts:region-note', { track, range: r })}
            title="Edit this note or adjust its timing"
          >
            <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{r.text}</span>
            <Pencil className="shrink-0 mt-0.5" size={12} />
          </button>
        </div>
      ))}
    </div>
  )
}

export function RegionEditor({ onSaved }: { onSaved: (source: ReviewSource) => void }) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState(false)
  useEffect(() => onApp('tts:region-note', ({ track, range }) => {
    if (!track.review) return
    if (audioEngine.getSnapshot().playing) audioEngine.togglePlayPause()
    setError('')
    setRemoving(false)
    const ms = (v: number) => Math.round(v * 1000) / 1000
    const end = Math.min(ms(range.end_s), track.dur ?? Infinity)
    const start = Math.max(0, Math.min(ms(range.start_s), ms(end - 0.05)))
    setDraft({ track, range: { ...range, start_s: start, end_s: end } })
  }), [])

  if (!draft) return null
  const { track, range } = draft
  const duration = track.dur ?? audioEngine.getSnapshot().duration
  const valid = range.start_s >= 0 && range.end_s <= duration && range.end_s - range.start_s >= 0.05 - 1e-6
  const cancel = () => { if (!busy) setDraft(null) }
  const submit = async () => {
    if (busy || !track.review || (!removing && (!valid || !range.text.trim()))) return
    setBusy(true)
    setError('')
    try {
      const change = removing && range.id ? { id: range.id, delete: true as const } : range
      const { regions } = await api.changeRegion(track.review, change)
      audioEngine.updateTracks((t) => t.id === track.id ? { ...t, regions } : t)
      if (audioEngine.getSnapshot().track?.id === track.id) audioEngine.clearLoop()
      onSaved(track.review)
      setDraft(null)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal
      open onClose={cancel} title={removing ? 'Delete this note?' : range.id ? 'Edit range note' : 'Note on selection'}
      subtitle={[track.title, track.subtitle].filter(Boolean).join(' · ')} width="max-w-md"
      footer={
        <>
          {range.id && !removing && (
            <Button variant="ghost" className="mr-auto text-[var(--danger)]" disabled={busy} onClick={() => setRemoving(true)}>
              <Trash2 size={14} /> Delete
            </Button>
          )}
          <Button variant="ghost" disabled={busy} onClick={removing ? () => setRemoving(false) : cancel}>Cancel</Button>
          <Button variant={removing ? 'danger' : 'primary'} disabled={busy || (!removing && (!range.text.trim() || !valid))} onClick={() => void submit()}>
            {removing ? 'Delete note' : busy ? 'Saving…' : 'Save note'}
          </Button>
        </>
      }
    >
      {removing ? <p className="text-sm break-words">{range.text}</p> : (
        <div className="space-y-3">
          <div className="flex gap-3">
            {(['start_s', 'end_s'] as const).map((field) => (
              <label key={field} className="flex-1 text-xs text-[var(--fg-muted)]">
                {field === 'start_s' ? 'Start' : 'End'} (seconds)
                <Input
                  type="number" step="0.001" min="0" max={duration} className="mt-1 font-mono"
                  value={Number.isFinite(range[field]) ? range[field] : ''}
                  onChange={(e) => setDraft({ track, range: { ...range, [field]: e.target.valueAsNumber } })}
                />
              </label>
            ))}
          </div>
          {!valid && <p className="text-xs text-[var(--warn)]">Select at least 0.05 s within the {duration.toFixed(3)} s recording.</p>}
          <Textarea
            autoFocus rows={3} aria-label="Range note" value={range.text} disabled={busy}
            placeholder="What do you hear here? What should change?"
            onChange={(e) => setDraft({ track, range: { ...range, text: e.target.value } })}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void submit()
              }
            }}
          />
          <p className="text-[11px] text-[var(--fg-muted)]">
            Saved in this project. Connected agents can read the note and timestamps with <code>listening_notes</code>.
          </p>
        </div>
      )}
      {error && <p role="alert" className="text-xs text-[var(--danger)] mt-2">{error}</p>}
    </Modal>
  )
}
