import React, { useEffect, useRef } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
  Repeat,
  RotateCcw,
  SkipBack,
  SkipForward,
  Square,
  Volume2,
  X,
} from 'lucide-react'
import { audioEngine, useAudioEngine } from '@/lib/audioEngine'
import type { ActiveTrack } from '@/types'
import { InteractiveWaveform, formatTime } from './InteractiveWaveform'
import { cn } from './ui'

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded border border-[var(--border-strong)] bg-[var(--bg-subtle)] text-[10px] font-mono font-medium text-[var(--fg-muted)] leading-none">
      {children}
    </kbd>
  )
}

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
      onClick={onClick}
      title={title}
      aria-label={title}
      disabled={disabled}
      className={cn(
        'w-7 h-7 shrink-0 inline-flex items-center justify-center rounded-md cursor-pointer transition-colors disabled:opacity-40 disabled:cursor-not-allowed',
        active
          ? 'text-[var(--accent)] bg-[var(--accent-soft)]'
          : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
      )}
    >
      {children}
    </button>
  )
}

function slotLabel(t: ActiveTrack | null): string {
  if (!t) return '—'
  return t.engine || t.title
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

export function GlobalTransportBar(): React.JSX.Element {
  const snap = useAudioEngine()
  const shell =
    'h-16 shrink-0 border-t border-[var(--border)] bg-[var(--bg-elevated)]/95 backdrop-blur-md px-4 flex items-center gap-3 z-30'

  if (!snap.track) {
    return (
      <div className={cn(shell, 'justify-center text-[11px] text-[var(--fg-faint)]')}>
        <div className="flex items-center gap-3 flex-wrap justify-center">
          <span className="inline-flex items-center gap-1.5">
            <Kbd>Space</Kbd> Play
          </span>
          <span className="opacity-50">·</span>
          <span className="inline-flex items-center gap-1.5">
            <Kbd>B</Kbd> A/B
          </span>
          <span className="opacity-50">·</span>
          <span className="inline-flex items-center gap-1.5">
            <Kbd>L</Kbd> Level-Match
          </span>
          <span className="opacity-50">·</span>
          <span className="inline-flex items-center gap-1.5">
            <Kbd>⌘K</Kbd> Command Palette
          </span>
          <span className="opacity-50">·</span>
          <span className="inline-flex items-center gap-1.5">
            <Kbd>?</Kbd> Shortcuts
          </span>
        </div>
      </div>
    )
  }

  const track = snap.track
  const dur = snap.duration || track.dur || 0
  const hasA = Boolean(snap.slotA)
  const hasB = Boolean(snap.slotB)
  const hasAB = hasA && hasB
  const hasLoop = snap.loopStart !== null && snap.loopEnd !== null
  const hasQueue = snap.queue.length > 0

  let gainText = 'off'
  if (snap.levelMatched) {
    if (typeof track.lufs !== 'number') gainText = 'n/a'
    else {
      const db = snap.appliedGainDb
      gainText = `${db >= 0 ? '+' : '−'}${Math.abs(db).toFixed(1)} dB${snap.peakLimited ? ' peak-lim' : ''}`
    }
  }

  return (
    <div className={shell}>
      {/* Transport */}
      <div className="flex items-center gap-0.5 shrink-0">
        <IconBtn onClick={() => audioEngine.skip(-2)} title="Back 2s">
          <SkipBack className="w-3.5 h-3.5" />
        </IconBtn>
        <button
          type="button"
          onClick={() => audioEngine.togglePlayPause()}
          title="Play / Pause (Space)"
          aria-label={snap.playing ? 'Pause' : 'Play'}
          className="w-9 h-9 mx-0.5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center hover:opacity-90 shadow-sm cursor-pointer shrink-0"
        >
          {snap.playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4 ml-0.5" />}
        </button>
        <IconBtn onClick={() => audioEngine.skip(2)} title="Forward 2s">
          <SkipForward className="w-3.5 h-3.5" />
        </IconBtn>
        <IconBtn onClick={() => audioEngine.seek(0)} title="Restart">
          <RotateCcw className="w-3.5 h-3.5" />
        </IconBtn>
        <IconBtn onClick={() => audioEngine.stop()} title="Stop">
          <Square className="w-3 h-3" />
        </IconBtn>
      </div>

      {/* Title */}
      <div className="min-w-0 w-36 lg:w-44 shrink-0">
        <div className="text-xs font-semibold text-[var(--fg)] truncate" title={track.title}>
          {track.title}
        </div>
        <div className="text-[11px] text-[var(--fg-muted)] truncate">
          {track.subtitle || track.engine || (track.providerType ?? '')}
        </div>
      </div>

      {/* Scrubber */}
      <div className="flex-1 min-w-0 flex items-center gap-2">
        <InteractiveWaveform track={track} variant="transport" height={32} className="flex-1 min-w-0" />
        {hasLoop && (
          <div
            className={cn(
              'flex items-center h-6 rounded-md shrink-0 text-[11px] font-mono tabular-nums',
              snap.loopEnabled ? 'bg-[var(--accent-soft)] text-[var(--accent)]' : 'bg-[var(--bg-subtle)] text-[var(--fg-muted)]',
            )}
          >
            <button
              type="button"
              onClick={() => audioEngine.toggleLoop()}
              title="Toggle loop (⇧L)"
              className="inline-flex items-center gap-1 pl-1.5 pr-1 h-full cursor-pointer"
            >
              <Repeat className="w-3 h-3" />
              <span className="hidden xl:inline">
                {formatTime(snap.loopStart ?? 0)}–{formatTime(snap.loopEnd ?? 0)}
              </span>
              <span className="text-[10px] opacity-70">⇧L</span>
            </button>
            <button
              type="button"
              onClick={() => audioEngine.clearLoop()}
              title="Clear loop (Esc)"
              aria-label="Clear loop"
              className="inline-flex items-center pr-1.5 pl-0.5 h-full cursor-pointer opacity-70 hover:opacity-100"
            >
              <X className="w-3 h-3" />
            </button>
          </div>
        )}
        <TimeReadout duration={dur} />
      </div>

      {/* A/B slots */}
      {(hasA || hasB) && (
        <div className="flex items-center gap-1.5 shrink-0">
          <div className="flex items-center h-7 rounded-md bg-[var(--bg-subtle)] p-0.5 text-[11px]">
            {(['A', 'B'] as const).map((slot, i) => {
              const t = slot === 'A' ? snap.slotA : snap.slotB
              const active = snap.activeSlot === slot && t !== null && t.id === track.id
              return (
                <React.Fragment key={slot}>
                  {i === 1 && <span className="w-px h-3.5 bg-[var(--border-strong)] mx-0.5" />}
                  <button
                    type="button"
                    disabled={!t}
                    onClick={() => audioEngine.selectSlot(slot)}
                    title={t ? `${slot}: ${t.title}${t.subtitle ? ` · ${t.subtitle}` : ''} (B toggles)` : `Slot ${slot} empty`}
                    className={cn(
                      'h-6 px-2 rounded-[5px] max-w-[9rem] truncate cursor-pointer transition-colors disabled:cursor-default disabled:opacity-50',
                      active
                        ? 'bg-[var(--accent)] text-[var(--accent-fg)] shadow-sm'
                        : 'text-[var(--fg-muted)] hover:text-[var(--fg)]',
                    )}
                  >
                    <span className="font-semibold">{slot}</span>
                    <span className="opacity-70"> · </span>
                    {slotLabel(t)}
                  </button>
                </React.Fragment>
              )
            })}
          </div>
          {hasAB && (
            <button
              type="button"
              onClick={() => audioEngine.setAlignByPercent(!snap.alignByPercent)}
              title={
                snap.alignByPercent
                  ? 'Align by percent: switching keeps the same relative position'
                  : 'Align by seconds: switching keeps the same absolute time'
              }
              className={cn(
                'h-7 px-2 rounded-md text-[11px] font-mono cursor-pointer transition-colors',
                snap.alignByPercent
                  ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'text-[var(--fg-muted)] hover:bg-[var(--bg-subtle)]',
              )}
            >
              Align %
            </button>
          )}
        </div>
      )}

      {/* Level-match, rate, queue */}
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          type="button"
          onClick={() => audioEngine.setLevelMatched(!snap.levelMatched)}
          title={`Level-Match (L): equalize loudness to ${snap.targetLufs} LUFS (BS.1770), peak ceiling −1 dBTP`}
          className={cn(
            'inline-flex items-center gap-1.5 h-7 px-2 rounded-md text-[11px] font-medium cursor-pointer transition-colors',
            snap.levelMatched
              ? 'bg-[var(--local-soft)] text-[var(--local)]'
              : 'text-[var(--fg-muted)] hover:bg-[var(--bg-subtle)]',
          )}
        >
          <Volume2 className="w-3.5 h-3.5" />
          <span className="hidden 2xl:inline">Level-Match</span>
          <span className={cn('font-mono tabular-nums', snap.peakLimited && 'text-[var(--warn)]')}>{gainText}</span>
        </button>

        <select
          value={snap.playbackRate}
          onChange={(e) => audioEngine.setPlaybackRate(parseFloat(e.target.value))}
          className="h-7 px-1 text-[11px] font-mono rounded-md bg-transparent text-[var(--fg-muted)] hover:bg-[var(--bg-subtle)] cursor-pointer focus:outline-none"
          title="Playback speed"
        >
          {RATES.map((r) => (
            <option key={r} value={r}>
              {r.toFixed(2).replace(/0$/, '')}x
            </option>
          ))}
        </select>

        {hasQueue && (
          <div className="flex items-center gap-0.5">
            <IconBtn onClick={() => audioEngine.prevCut()} title="Previous cut" disabled={snap.queueIndex <= 0}>
              <ChevronLeft className="w-3.5 h-3.5" />
            </IconBtn>
            <span className="text-[11px] font-mono tabular-nums text-[var(--accent)] whitespace-nowrap">
              Cut {snap.queueIndex + 1}/{snap.queue.length}
            </span>
            <IconBtn
              onClick={() => audioEngine.nextCut()}
              title="Next cut"
              disabled={snap.queueIndex + 1 >= snap.queue.length}
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </IconBtn>
          </div>
        )}
      </div>
    </div>
  )
}
