import { useCallback, useState } from 'react'
import { ArrowRight, Cloud, Cpu, Download } from 'lucide-react'
import { setupDestination, setupSizeText } from '@/lib/engineState'
import type { HubEngine, Job } from '@/types'
import { Badge, Button, Card, cn } from '@/components/ui'
import { SetupProgress } from '@/components/shell/SetupProgress'
import { useEngineSetup } from '@/components/shell/engineSetup'

interface Props {
  onOpenHub: () => void
  engines: HubEngine[]
  jobs: Job[]
  onRefresh: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}

/** Starter engines; the hub's own title, size and license win once the engine list is loaded. */
const STARTERS = [
  { name: 'kokoro', title: 'Kokoro', blurb: 'English and multilingual, natural voices', size: '~353 MB', tr: false },
  { name: 'piper', title: 'Piper', blurb: 'Turkish and English, instant on the CPU', size: '~126 MB', tr: true },
]

export function Onboarding({ onOpenHub, engines, jobs, onRefresh, onToast }: Props) {
  const onError = useCallback((msg: string) => onToast(msg, 'err'), [onToast])
  const setup = useEngineSetup(jobs, onRefresh, onError)

  // Without a hub list (it failed to load) offer both; otherwise only starters this build can actually run
  const options = STARTERS.map((s) => ({ ...s, engine: engines.find((e) => e.name === s.name) })).filter(
    (o) => engines.length === 0 || (o.engine?.runnable && o.engine.provider_type === 'local'),
  )
  const [picked, setPicked] = useState(options[0]?.name ?? 'kokoro')
  const active = options.map((o) => ({ o, state: setup.stateFor(o.name) })).find((x) => x.state)
  const current = active?.o ?? options.find((o) => o.name === picked) ?? options[0]
  const sizeOf = (o: (typeof options)[number]) => (o.engine && setupSizeText(o.engine)) || o.size

  return (
    <Card className="p-5 space-y-4">
      <div className="space-y-1">
        <h2 className="text-sm font-semibold text-[var(--fg)]">Choose a voice engine to start</h2>
        <p className="flex items-center gap-2 text-xs text-[var(--fg-muted)]">
          <Cpu size={14} className="text-[var(--local)] shrink-0" />
          Local engines run on this Mac, so your text and audio stay here.
        </p>
      </div>

      {options.length > 0 && (
        <div role="radiogroup" aria-label="Starter engine" className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {options.map((o) => {
            const selected = current?.name === o.name
            const tr = o.engine ? o.engine.specs?.turkish === 'native' : o.tr
            return (
              <button
                key={o.name}
                type="button"
                role="radio"
                aria-checked={selected}
                disabled={Boolean(active)}
                onClick={() => setPicked(o.name)}
                className={cn(
                  'text-left rounded-lg border p-3 space-y-1 transition-colors cursor-pointer disabled:cursor-default',
                  selected
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]/40'
                    : 'border-[var(--border)] enabled:hover:bg-[var(--bg-subtle)] disabled:opacity-60',
                )}
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="text-xs font-semibold text-[var(--fg)] truncate">{o.engine?.title ?? o.title}</span>
                  {tr && <Badge tone="accent" className="px-1.5">TR</Badge>}
                  <span className="ml-auto font-mono tabular-nums text-[11px] text-[var(--fg-muted)] shrink-0">{sizeOf(o)}</span>
                </div>
                <div className="text-[11px] text-[var(--fg-muted)]">{o.blurb}</div>
              </button>
            )
          })}
        </div>
      )}

      {active?.state ? (
        <SetupProgress state={active.state} onCancel={() => void setup.cancel(active.o.name)} />
      ) : (
        <div className="space-y-2">
          {current && setup.outcomeFor(current.name) === 'cancelled' && (
            <p className="text-[11px] text-[var(--fg-faint)]">Download cancelled. Start again any time.</p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {current && (
              <Button
                variant="primary"
                disabled={setup.isStarting(current.name)}
                onClick={() => void setup.start(current.engine ?? { name: current.name, installed: false })}
              >
                <Download size={14} />
                {setup.isStarting(current.name)
                  ? 'Starting…'
                  : current.engine?.installed
                    ? 'Download weights'
                    : 'Download & Install'}
                <span className="font-mono tabular-nums opacity-75">{sizeOf(current)}</span>
              </Button>
            )}
            <Button variant={current ? 'ghost' : 'primary'} onClick={onOpenHub}>
              Open Model Hub <ArrowRight size={14} />
            </Button>
          </div>
        </div>
      )}

      {current && (
        <p className="text-[11px] text-[var(--fg-faint)] leading-relaxed">
          Weights go to <span className="font-mono">{setupDestination({ name: current.name, download_dir: current.engine?.download_dir })}</span>
          {!current.engine?.installed && (
            <>
              , an isolated Python environment to <span className="font-mono">~/.tts-takes/engines/{current.name}</span>
            </>
          )}
          .{current.engine?.license ? ` License: ${current.engine.license}.` : ''} You can cancel any time.
        </p>
      )}

      <p className="flex items-center gap-2 text-[11px] text-[var(--fg-muted)]">
        <Cloud size={14} className="text-[var(--cloud)] shrink-0" />
        Prefer a cloud voice? Connect an API key in the Model Hub; nothing is sent without your consent.
      </p>
    </Card>
  )
}
