import React, { useEffect, useRef } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
  Repeat,
  Square,
  Volume2,
  X,
} from 'lucide-react'
import { audioEngine, useAudioEngine } from '@/lib/audioEngine'
import { AddRegionNote } from './takes/RegionNotes'
import { InteractiveWaveform, formatTime } from './InteractiveWaveform'
import { Button, cn } from './ui'

function IconBtn({
  onClick,
  title,
  children,
  active,
  disabled,
}: {
  onClick: () => void
  title: string
  children: React.ReactNode
  active?: boolean
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      onClick={(e) => { if (e.detail) e.currentTarget.blur(); onClick() }}
      title={title}
      aria-label={title}
      disabled={disabled}
      className={cn(
        'w-8 h-8 shrink-0 inline-flex items-center justify-center rounded-md cursor-pointer transition-colors disabled:opacity-40 disabled:cursor-not-allowed',
        active
          ? 'text-[var(--accent)] bg-[var(--accent-soft)]'
          : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
      )}
    >
      {children}
    </button>
  )
}

function TimeReadout({ duration }: { duration: number }) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.textContent = formatTime(audioEngine.getTime())
    return audioEngine.subscribeTime((t) => {
      el.textContent = formatTime(t)
    })
  }, [])
  return (
    <span className="font-mono text-[11px] tabular-nums text-[var(--fg-muted)] whitespace-nowrap shrink-0">
      <span ref={ref} className="text-[var(--fg)]">
        0:00.00
      </span>
      <span className="text-[var(--fg-faint)]"> / {formatTime(duration)}</span>
    </span>
  )
}

const RATES = [0.75, 0.9, 1, 1.15, 1.3, 1.5]

export function GlobalTransportBar(): React.JSX.Element | null {
  const snap = useAudioEngine()
  const { track, slotA, slotB, activeSlot, loopStart, loopEnd } = snap
  const shell = 'shrink-0 border-t bg-[var(--bg-elevated)] px-4 z-30'
  if (!track) return null

  const duration = snap.duration || track.dur || 0
  const compare = activeSlot && slotA && slotB && slotA.url !== slotB.url && !snap.queue.length && !track.blind
  const selected = loopStart !== null && loopEnd !== null
  const measured = typeof track.lufs === 'number' && !track.blind
  const gain = `${snap.appliedGainDb > 0 ? '+' : ''}${snap.appliedGainDb.toFixed(1)} dB`
  return (
    <section className={shell} aria-label="Audio player">
      {(compare || selected || snap.queue.length > 0) && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 py-2 border-b border-[var(--border)] text-xs text-[var(--fg-muted)]">
          {compare && (
            <div className="flex items-center gap-1">
              <span className="hidden lg:inline mr-1.5">Compare</span>
              {(['A', 'B'] as const).map((slot) => {
                const candidate = slot === 'A' ? slotA : slotB
                const current = activeSlot === slot
                return (
                  <button
                    key={slot}
                    type="button"
                    onClick={(e) => { if (e.detail) e.currentTarget.blur(); audioEngine.selectSlot(slot) }}
                    aria-pressed={current}
                    title={`${candidate.title} · ${candidate.subtitle || ''} · Press B to switch`}
                    className={cn(
                      'h-7 px-2 rounded-md max-w-[min(28vw,200px)] truncate cursor-pointer motion-safe:transition-colors',
                      current ? 'bg-[var(--accent)] text-[var(--accent-fg)]' : 'bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]',
                    )}
                  >
                    <b className="mr-1.5">{slot}</b>{candidate.title}
                  </button>
                )
              })}
              <IconBtn onClick={audioEngine.clearComparison} title="End comparison and unpin both takes">
                <X size={15} />
              </IconBtn>
            </div>
          )}
          {snap.queue.length > 0 && (
            <div className="flex items-center gap-1">
              <IconBtn onClick={audioEngine.prevCut} title="Previous take" disabled={snap.queueIndex <= 0}>
                <ChevronLeft size={16} />
              </IconBtn>
              <span className="tabular-nums">Take {snap.queueIndex + 1} of {snap.queue.length}</span>
              <IconBtn onClick={audioEngine.nextCut} title="Next take" disabled={snap.queueIndex + 1 >= snap.queue.length}>
                <ChevronRight size={16} />
              </IconBtn>
            </div>
          )}
          {selected && (
            <div className="flex items-center gap-2 flex-wrap">
              <Button
                size="xs" variant="ghost"
                aria-pressed={snap.loopEnabled}
                className={snap.loopEnabled ? 'bg-[var(--accent-soft)] text-[var(--fg)]' : ''}
                onClick={audioEngine.toggleLoop}
                title="Repeat this range without changing your selection (Shift+L)"
              >
                <Repeat size={14} /> {snap.loopEnabled ? 'Loop on' : 'Loop off'}
              </Button>
              <span className="font-mono text-[11px]">{formatTime(loopStart)} – {formatTime(loopEnd)}</span>
              <AddRegionNote compact track={track} start={loopStart} end={loopEnd} />
              <IconBtn onClick={audioEngine.clearLoop} title="Clear selection (Esc)"><X size={15} /></IconBtn>
            </div>
          )}
        </div>
      )}

      <div className="flex flex-wrap md:flex-nowrap items-center gap-x-3 gap-y-2 py-2.5">
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            onClick={(e) => { if (e.detail) e.currentTarget.blur(); audioEngine.togglePlayPause() }}
            title="Play / pause (Space)" aria-label={snap.playing ? 'Pause' : 'Play'}
            className="size-11 mx-1 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] inline-flex items-center justify-center hover:opacity-90 shadow-sm cursor-pointer"
          >
            {snap.playing ? <Pause size={18} fill="currentColor" /> : <Play size={18} className="ml-0.5" fill="currentColor" />}
          </button>
          <IconBtn onClick={audioEngine.stop} title="Stop and rewind"><Square size={14} fill="currentColor" /></IconBtn>
        </div>

        <div className="min-w-0 flex-1 md:flex-none md:w-36 xl:w-48">
          <div className="text-[13px] font-semibold text-[var(--fg)] truncate" title={track.title}>{track.title}</div>
          {track.subtitle && !track.title.toLowerCase().includes(track.subtitle.toLowerCase()) && (
            <div className="text-xs text-[var(--fg-muted)] truncate" title={track.subtitle}>{track.subtitle}</div>
          )}
        </div>

        <div className="order-last md:order-none flex items-center gap-3 min-w-0 w-full md:w-auto md:flex-1">
          <InteractiveWaveform track={track} variant="transport" height={44} className="flex-1 min-w-0" />
          <TimeReadout duration={duration} />
        </div>
        <div className="flex items-center gap-2">
          <select
            value={snap.playbackRate}
            onChange={(e) => audioEngine.setPlaybackRate(parseFloat(e.target.value))}
            className="h-8 px-1.5 text-xs tabular-nums rounded-lg bg-[var(--bg-subtle)] text-[var(--fg)] cursor-pointer"
            title="Change speed while keeping the original pitch" aria-label="Playback speed"
          >
            {RATES.map((r) => <option key={r} value={r}>{r}×</option>)}
          </select>
          <button
            type="button"
            aria-label="Match loudness"
            aria-pressed={snap.levelMatched}
            title={`Match loudness (L) · ${snap.levelMatched ? measured ? gain : track.blind ? 'On' : 'No measurement for this audio' : 'Off'}`}
            onClick={(e) => {
              if (e.detail) e.currentTarget.blur()
              audioEngine.setLevelMatched(!snap.levelMatched)
            }}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 px-2.5 rounded-lg text-xs font-medium cursor-pointer transition-colors',
              snap.levelMatched ? 'bg-[var(--accent-soft)] text-[var(--accent)]' : 'text-[var(--fg-muted)] hover:bg-[var(--bg-hover)]',
            )}
          >
            <Volume2 size={16} />
            <span className="hidden lg:inline">Match loudness</span>
          </button>
        </div>
      </div>
    </section>
  )
}
