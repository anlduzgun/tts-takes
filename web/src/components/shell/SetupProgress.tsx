import { X } from 'lucide-react'
import { Button, ProgressBar } from '@/components/ui'
import type { EngineSetupState } from '@/components/shell/engineSetup'

/** Live Download & Install progress: step, percentage, latest message ("model.onnx: 12.0 / 63.0 MB") and Cancel. */
export function SetupProgress({ state, onCancel }: { state: EngineSetupState; onCancel: () => void }) {
  const { job } = state
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className="font-medium text-[var(--fg)] truncate">{state.label}</span>
        <span className="font-mono tabular-nums text-[var(--fg-muted)]">
          {job.progress != null ? `${Math.round(job.progress)}%` : '…'}
        </span>
      </div>
      <ProgressBar value={job.progress} />
      <div className="flex items-center gap-2">
        <span className="flex-1 min-w-0 truncate text-[11px] font-mono text-[var(--fg-faint)]" title={job.message}>
          {job.message || 'Starting…'}
        </span>
        {state.cancellable && (
          <Button size="xs" variant="ghost" disabled={state.cancelling} onClick={onCancel} title="Stop Download & Install">
            <X className="w-3 h-3" />
            {state.cancelling ? 'Cancelling…' : 'Cancel'}
          </Button>
        )}
      </div>
    </div>
  )
}
