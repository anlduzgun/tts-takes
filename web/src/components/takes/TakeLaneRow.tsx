import React from 'react'
import { Bot, Pause, Play, Sparkles } from 'lucide-react'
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
  lead: 'w-8', // tree connector + [#n]
  play: 'w-9',
  label: 'flex-1 @[720px]:flex-none @[720px]:w-[140px]',
  readout: 'w-12 @max-[430px]:hidden',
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
  /** One-line rationale (an agent's "why", a fork note). Shown in Details. */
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
  details?: boolean
  seed?: number | null
  editingNote?: boolean
  note?: React.ReactNode
  suggestionCount?: number
  suggestions?: React.ReactNode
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
  hidden,
  blind,
  actions,
  actionsWidth = 140,
  labelExtra,
  details,
  seed,
  editingNote,
  note,
  suggestionCount = 0,
  suggestions,
  waveHeight = 52,
  onFocus,
  className,
}: TakeLaneRowProps) {
  const isPlaying = useAudioSelector((s) => s.track?.id === track.id && s.playing)
  const slot = useAudioSelector((s) => (s.slotA?.id === track.id ? 'A' : s.slotB?.id === track.id ? 'B' : null))
  const [panel, setPanel] = React.useState<'notes' | 'agent' | null>(null)
  const [marker, setMarker] = React.useState<string | null>(null)
  const noteAction = actions?.find(a => a.key === 'note')
  const count = (track.regions?.length || 0) + Number(Boolean(noteAction?.active))
  const showNotes = panel === 'notes' && count > 0
  const tools = (actions || []).map(a => {
    if (a.key !== 'note' || !count) return a
    return {
      ...a, label: showNotes ? 'Hide notes' : count === 1 ? 'Show note' : 'Show notes', active: showNotes,
      icon: <>{a.icon}<span className="ml-0.5 text-[11px]">{count}</span></>,
      onClick: () => { setMarker(null); setPanel(showNotes ? null : 'notes') },
    }
  })
  if (suggestionCount && !blind) tools.push({
    key: 'agent', label: panel === 'agent' ? 'Hide agent suggestions' : 'Agent suggestions',
    icon: <><Sparkles size={16} /><span className="ml-0.5 text-[11px]">{suggestionCount}</span></>,
    active: panel === 'agent', onClick: () => setPanel(panel === 'agent' ? null : 'agent'),
  })
  const overMax = Boolean(maxDuration && dur && dur > maxDuration)
  const agentLabel = !blind && isAgentAuthor(author) ? formatAgentLabel(author as string) : null
  const why = !blind && origin ? origin.trim() : ''

  return (
    <div
      data-take-id={takeId ?? track.id}
      onMouseDown={() => onFocus?.()}
      className={cn(
        '@container group/lane relative rounded-xl px-1.5 py-3 transition-colors',
        isPlaying && 'tt-playing',
        'hover:bg-[var(--bg-hover)]/60',
        focused && 'bg-[var(--bg-hover)]/50',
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
            'shrink-0 flex items-center justify-center w-9 h-9 rounded-full transition-colors cursor-pointer',
            isPlaying
              ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
              : 'bg-[var(--accent-soft)] text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--accent-fg)]',
          )}
        >
          {isPlaying ? <Pause className="w-3 h-3" /> : <Play className="w-3.5 h-3.5 fill-current translate-x-[1px]" />}
        </button>

        {/* Label column */}
        <div className={cn('min-w-0 shrink-0', LANE_COLS.label)}>
          <div className="flex items-center gap-1.5 min-w-0">
            <span className={cn('text-[13px] font-medium truncate', isPlaying && 'text-[var(--accent)]')} title={[label, !blind && engine].filter(Boolean).join(' · ')}>
              {label}
            </span>
            {slot && (
              <span className="shrink-0 px-1 rounded text-[10px] font-mono font-semibold bg-[var(--accent-soft)] text-[var(--accent)]">
                {slot}
              </span>
            )}
          </div>
          {!blind && (agentLabel || providerType === 'cloud') && (
            <div className="mt-0.5 flex items-center gap-1 min-w-0 overflow-hidden">
              {engine && providerType === 'cloud' && (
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
          {!blind && labelExtra && <div className="mt-1 flex">{labelExtra}</div>}
        </div>

        {/* Waveform (flex) */}
        <div className="order-last w-full @[720px]:order-none @[720px]:flex-1 min-w-[120px]">
          <InteractiveWaveform
            track={track}
            height={waveHeight}
            variant="lane"
            timeScaleMax={blind ? undefined : timeScaleMax}
            maxDuration={!blind && (details || overMax) ? maxDuration : null}
            pauses={details ? pauses : undefined}
            onActivate={onFocus}
            onMarker={blind ? undefined : (id) => {
              setMarker(id)
              setPanel('notes')
            }}
          />
        </div>

        <div className={cn('shrink-0 text-right text-xs tabular-nums', LANE_COLS.readout,
          overMax ? 'text-[var(--warn)] font-medium' : 'text-[var(--fg-muted)]')}
          title={overMax ? 'Longer than the target of ' + maxDuration + 's' : undefined}>
          {!blind && dur != null && dur.toFixed(2) + 's'}
        </div>

        {actionsWidth > 0 && (
          <div className="flex shrink-0 items-center justify-end gap-1" style={{ width: actionsWidth }}>
            <TakeActions actions={tools} onFocus={onFocus} />
          </div>
        )}
      </div>

      {!blind && details && (
        <div className="tt-measurements">
          {engine && <span>{engine}</span>}
          {seed != null && <span>Seed {seed}</span>}
          {maxDuration != null && <span>Max {maxDuration}s</span>}
          {lufs != null && <span title="Loudness">{lufs.toFixed(1)} LUFS</span>}
          {pitchHz != null && <span title="Pitch">{Math.round(pitchHz)} Hz</span>}
          {pitchRangeSt != null && <span title="Pitch range">±{pitchRangeSt} st</span>}
          {diffChips?.map(c => <span className="text-[var(--accent)]" key={c.key}>{c.label}</span>)}
          {why && <span className="basis-full break-words">{why}</span>}
        </div>
      )}
      {track.review && !blind && (
        <div className="@[720px]:ml-20">
          <RegionNotes track={track} expanded={showNotes} marker={marker} />
          {(editingNote || showNotes) && note}
          {showNotes && !note && noteAction && (
            <button type="button" className="text-xs text-[var(--accent)] py-1 cursor-pointer" onClick={noteAction.onClick}>
              + Note on the whole take
            </button>
          )}
          {suggestions && <div hidden={panel !== 'agent'}>{suggestions}</div>}
        </div>
      )}
    </div>
  )
}
