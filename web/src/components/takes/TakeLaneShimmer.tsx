import { AlertCircle, Check, Loader2 } from 'lucide-react'
import { cn } from '@/components/ui'
import { LANE_COLS } from './TakeLaneRow'

export type ShimmerStatus = 'queued' | 'running' | 'done' | 'failed'

export interface TakeLaneShimmerProps {
  label: string
  engine?: string
  providerType?: 'local' | 'cloud'
  status: ShimmerStatus
  /** Seconds since the job started. */
  elapsed?: number
  depth?: number
  /** Same as the TakeLaneRows it sits among, so columns line up. */
  actionsWidth?: number
}

/** Placeholder lane shown while a take is being synthesized. Geometry matches TakeLaneRow. */
export function TakeLaneShimmer({
  label,
  engine,
  providerType,
  status,
  elapsed,
  depth = 0,
  actionsWidth = 140,
}: TakeLaneShimmerProps) {
  const statusText =
    status === 'running' ? 'synthesizing' : status === 'queued' ? 'queued' : status === 'done' ? 'done' : 'failed'
  return (
    <div className="@container px-1.5 py-2" aria-busy={status === 'running' || status === 'queued'}>
      <div className="flex flex-wrap @[720px]:flex-nowrap items-center gap-2 min-h-[40px]">
        <div className={cn('shrink-0 flex justify-end pr-0.5', LANE_COLS.lead)} style={{ paddingLeft: depth * 9 }}>
          {status === 'running' ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--accent)]" />
          ) : status === 'done' ? (
            <Check className="w-3.5 h-3.5 text-[var(--local)]" />
          ) : status === 'failed' ? (
            <AlertCircle className="w-3.5 h-3.5 text-[var(--danger)]" />
          ) : (
            <span className="font-mono text-[11px] text-[var(--fg-faint)]">…</span>
          )}
        </div>
        <div className="shrink-0 w-8 h-8 rounded-full bg-[var(--bg-subtle)]" />
        <div className={cn('min-w-0 shrink-0', LANE_COLS.label)}>
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="text-xs font-medium text-[var(--fg-muted)] truncate">{label}</span>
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
          </div>
          <div
            className={cn(
              'text-[10px] font-mono mt-0.5',
              status === 'failed' ? 'text-[var(--danger)]' : 'text-[var(--fg-faint)]',
            )}
          >
            {statusText}
          </div>
        </div>
        <div className="order-last w-full @[720px]:order-none @[720px]:flex-1 min-w-[120px]">
          <div
            className={cn(
              'h-[34px] rounded-md',
              status === 'running' || status === 'queued' ? 'tt-shimmer' : 'bg-[var(--bg-subtle)]',
              status === 'queued' && 'opacity-50',
            )}
          />
        </div>
        <div className={cn('shrink-0 text-right font-mono text-[11px] tabular-nums text-[var(--fg-muted)]', LANE_COLS.readout)}>
          {elapsed != null && status !== 'queued' ? `${elapsed.toFixed(0)}s` : ''}
        </div>
        {actionsWidth > 0 && <div className="shrink-0" style={{ width: actionsWidth }} />}
      </div>
    </div>
  )
}
