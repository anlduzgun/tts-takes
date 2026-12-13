import React from 'react'
import { Bot, Pause, Play, Star } from 'lucide-react'
import type { ActiveTrack } from '@/types'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { formatAgentLabel, isAgentAuthor } from '@/lib/agentBrief'
import { InteractiveWaveform } from '@/components/InteractiveWaveform'
import { cn } from '@/components/ui'
import { RegionNotes } from './RegionNotes'
import { TakeActions } from './TakeActions'
import type { DiffChip } from './diffChips'

/**
 * Fixed column geometry shared by every lane row (and the shimmer placeholder),
 * so stacked rows' waveforms start/end at the same x and a shared `timeScaleMax`
 * / `maxDuration` lines up vertically across rows.
 */
export const LANE_COLS = {
  lead: 'w-[44px]', // tree connector + [#n]
  play: 'w-8',
  label: 'flex-1 @[720px]:flex-none @[720px]:w-[162px]',
  readout: 'w-[122px] @max-[490px]:hidden',
}

export interface TakeLaneAction {
  key: string
  /** Tooltip / aria label. Put the shortcut in `shortcut` (shown in the tooltip). */
  label: string
  icon: React.ReactNode
  onClick: (e: React.MouseEvent<HTMLButtonElement>) => void
  shortcut?: string
  /** Highlight (e.g. slot A pinned, starred). */
  active?: boolean
  tone?: 'default' | 'accent' | 'danger' | 'local' | 'star'
  disabled?: boolean
}

export interface TakeLaneRowProps {
  /** Stable id for roving focus / scrolling (`data-take-id`). Defaults to track.id. */
  takeId?: string
  /** 1-based display index → `[#1]`. */
  index: number
  track: ActiveTrack
  label: string
  engine?: string
  providerType?: 'local' | 'cloud'
  /** Who made the take. Agent authors ('claude', 'codex', …) get a small pill next to the engine (not in blind mode). */
  author?: string | null
  /** One-line rationale (an agent's "why", a fork note). Shown muted and truncated; full text in the tooltip. */
  origin?: string | null
  dur?: number | null
  lufs?: number | null
  pitchHz?: number | null
  pitchRangeSt?: number | null
  /** Over this → dur readout turns amber; also drawn as the dashed max line. */
  maxDuration?: number | null
  /** Shared time axis (seconds) for all rows in a stack. */
  timeScaleMax?: number
  pauses?: Array<[number, number]>
  diffChips?: DiffChip[]
  /** Lineage tree (from buildLineage). */
  depth?: number
  isLastChild?: boolean
  guides?: boolean[]
  focused?: boolean
  picked?: boolean
  starred?: boolean
  hidden?: boolean
  /** Blind mode: hide engine badge, metrics and diff chips. */
  blind?: boolean
  /** Quick actions and overflow menu (fixed-width slot, right-aligned). */
  actions?: TakeLaneAction[]
  /** Width of the actions slot in px (reserve the same on every row of a stack). Default 140. */
  actionsWidth?: number
  /** Extra inline content under the label (e.g. an "In script · [04]" pill). */
  labelExtra?: React.ReactNode
  /** Full-width content under the row, aligned with the label column (notes, etc.). */
  footer?: React.ReactNode
  waveHeight?: number
  /** Row clicked / waveform activated → set roving focus. */
  onFocus?: () => void
  className?: string
}

/** Tree connector drawn inside the fixed lead column. */
function TreeConnector({ depth, isLast, guides }: { depth: number; isLast?: boolean; guides?: boolean[] }) {
  if (depth <= 0) return null
  const d = Math.min(depth, 3)
  const step = 9
  return (
    <span className="relative self-stretch shrink-0" style={{ width: d * step }} aria-hidden>
      {(guides || []).slice(0, d - 1).map((g, i) =>
        g ? (
          <span
            key={i}
            className="absolute top-0 bottom-0 border-l border-[var(--border-strong)]"
            style={{ left: i * step + 3 }}
          />
        ) : null,
      )}
      <span
        className={cn('absolute top-0 border-l border-[var(--border-strong)]', isLast ? 'h-1/2' : 'bottom-0')}
        style={{ left: (d - 1) * step + 3 }}
      />
      <span
        className="absolute top-1/2 border-t border-[var(--border-strong)]"
        style={{ left: (d - 1) * step + 3, width: step - 2 }}
      />
    </span>
  )
}

export function TakeLaneRow({
  takeId,
  index,
  track,
  label,
  engine,
  providerType,
  author,
  origin,
  dur,
  lufs,
  pitchHz,
  pitchRangeSt,
  maxDuration,
  timeScaleMax,
  pauses,
  diffChips,
  depth = 0,
  isLastChild,
  guides,
  focused,
  picked,
  starred,
  hidden,
  blind,
  actions,
  actionsWidth = 140,
  labelExtra,
  footer,
  waveHeight = 34,
  onFocus,
  className,
}: TakeLaneRowProps) {
  const isPlaying = useAudioSelector((s) => s.track?.id === track.id && s.playing)
  const slot = useAudioSelector((s) => (s.slotA?.id === track.id ? 'A' : s.slotB?.id === track.id ? 'B' : null))
  const overMax = Boolean(maxDuration && dur && dur > maxDuration)
  const agentLabel = !blind && isAgentAuthor(author) ? formatAgentLabel(author as string) : null
  const why = !blind && origin ? origin.trim() : ''

  return (
    <div
      data-take-id={takeId ?? track.id}
      onMouseDown={() => onFocus?.()}
      className={cn(
        '@container group/lane relative rounded-lg px-1.5 py-2 transition-colors',
        'hover:bg-[var(--bg-hover)]/60',
        focused && 'bg-[var(--bg-hover)]/70 ring-1 ring-[var(--accent)]/60',
        picked && !focused && 'ring-1 ring-[var(--local)]/60',
        hidden && 'opacity-50',
        className,
      )}
    >
      <div className="flex flex-wrap @[720px]:flex-nowrap items-center gap-2 min-h-[40px]">
        {/* Lead: tree + index */}
        <div className={cn('flex items-stretch self-stretch shrink-0', LANE_COLS.lead)}>
          <TreeConnector depth={depth} isLast={isLastChild} guides={guides} />
          <span
            className={cn(
              'self-center font-mono text-[11px] tabular-nums ml-auto pr-0.5',
              focused ? 'text-[var(--accent)]' : 'text-[var(--fg-faint)]',
            )}
          >
            #{index}
          </span>
        </div>

        {/* Play */}
        <button
          type="button"
          onClick={(e) => {
            onFocus?.()
            // Buttons count as typing targets; drop focus so J/K/S… keep working.
            e.currentTarget.blur()
            if (e.shiftKey && !blind) audioEngine.compareWithCurrent(track)
            else audioEngine.play(track)
          }}
          title={isPlaying ? 'Pause' : blind ? 'Play candidate' : 'Play · Shift-click to compare with the current take'}
          aria-label={`${isPlaying ? 'Pause' : 'Play'} ${track.title}`}
          className={cn(
            'shrink-0 flex items-center justify-center w-8 h-8 rounded-full transition-colors cursor-pointer',
            isPlaying
              ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
              : 'bg-[var(--bg-subtle)] text-[var(--fg)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent)]',
          )}
        >
          {isPlaying ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3 translate-x-[1px]" />}
        </button>

        {/* Label column */}
        <div className={cn('min-w-0 shrink-0', LANE_COLS.label)}>
          <div className="flex items-center gap-1.5 min-w-0">
            {starred && <Star className="w-3 h-3 shrink-0 text-[var(--star)]" fill="currentColor" aria-label="Starred" />}
            <span className="text-xs font-medium text-[var(--fg)] truncate" title={label}>
              {label}
            </span>
            {slot && (
              <span className="shrink-0 px-1 rounded text-[10px] font-mono font-semibold bg-[var(--accent-soft)] text-[var(--accent)]">
                {slot}
              </span>
            )}
          </div>
          {!blind && (engine || agentLabel) && (
            <div className="mt-0.5 flex items-center gap-1 min-w-0 overflow-hidden">
              {engine && (
                <span
                  className={cn(
                    'shrink-0 px-1.5 py-px rounded text-[10px] font-medium leading-tight',
                    providerType === 'cloud'
                      ? 'bg-[var(--cloud-soft)] text-[var(--cloud)]'
                      : 'bg-[var(--local-soft)] text-[var(--local)]',
                  )}
                >
                  {engine}
                </span>
              )}
              {agentLabel && (
                <span
                  title={`Proposed by ${agentLabel} (agent) · you decide whether to keep it`}
                  className="min-w-0 inline-flex items-center gap-0.5 px-1.5 py-px rounded text-[10px] font-medium leading-tight bg-[var(--accent-soft)] text-[var(--accent)]"
                >
                  <Bot className="w-2.5 h-2.5 shrink-0" aria-hidden />
                  <span className="truncate">{agentLabel}</span>
                </span>
              )}
            </div>
          )}
          {((!blind && diffChips && diffChips.length > 0) || labelExtra) && (
            <div className="flex items-center gap-1 mt-0.5 overflow-hidden whitespace-nowrap">
              {labelExtra}
              {!blind &&
                (diffChips || []).map((c) => (
                  <span
                    key={c.key}
                    title={c.label}
                    className="shrink-0 max-w-[150px] truncate px-1.5 rounded bg-[var(--bg-subtle)] text-[10px] font-mono text-[var(--fg-muted)] leading-[16px]"
                  >
                    {c.label}
                  </span>
                ))}
            </div>
          )}
        </div>

        {/* Waveform (flex) */}
        <div className="order-last w-full @[720px]:order-none @[720px]:flex-1 min-w-[120px]">
          <InteractiveWaveform
            track={track}
            height={waveHeight}
            variant="lane"
            timeScaleMax={blind ? undefined : timeScaleMax}
            maxDuration={blind ? null : maxDuration}
            pauses={pauses}
            onActivate={onFocus}
          />
        </div>

        {/* Readout */}
        <div
          title={blind ? undefined : 'Duration and optional time limit · Loudness (LUFS) · Pitch (Hz) and range (semitones)'}
          className={cn('shrink-0 text-right font-mono text-[11px] tabular-nums leading-tight', LANE_COLS.readout)}
        >
          {blind ? (
            <span className="text-[var(--fg-faint)]">— hidden —</span>
          ) : (
            <>
              <div className={cn(overMax ? 'text-[var(--warn)] font-semibold' : 'text-[var(--fg)]')}>
                {dur != null ? `${dur.toFixed(2)}s` : '—'}
                {maxDuration ? <span className="text-[var(--fg-faint)] font-normal"> /{maxDuration}</span> : null}
              </div>
              <div className="text-[var(--fg-muted)]">
                {lufs != null ? `${lufs.toFixed(1)} LUFS` : '—'}
                {pitchHz ? ` · ${Math.round(pitchHz)}Hz` : ''}
              </div>
              {pitchHz && pitchRangeSt ? (
                <div className="text-[var(--fg-muted)] text-[10px]">±{pitchRangeSt} st</div>
              ) : null}
            </>
          )}
        </div>

        {actionsWidth > 0 && (
          <div className="flex shrink-0 items-center justify-end gap-1" style={{ width: actionsWidth }}>
            <TakeActions actions={actions || []} onFocus={onFocus} />
          </div>
        )}
      </div>

      {why && (
        <div className="flex">
          <div className={cn('shrink-0', LANE_COLS.lead)} />
          <div className="shrink-0 w-8 ml-2" />
          <p
            title={origin ?? undefined}
            className="flex-1 min-w-0 ml-2 max-w-xl truncate text-[11px] leading-4 text-[var(--fg-faint)]"
          >
            {why}
          </p>
        </div>
      )}
      {track.review && (
        <div className="@[720px]:ml-[96px]">
          <RegionNotes track={track} blind={blind} />
        </div>
      )}
      {footer && (
        <div className="flex">
          <div className={cn('shrink-0', LANE_COLS.lead)} />
          <div className="shrink-0 w-8 ml-2" />
          <div className="flex-1 min-w-0 ml-2">{footer}</div>
        </div>
      )}
    </div>
  )
}
