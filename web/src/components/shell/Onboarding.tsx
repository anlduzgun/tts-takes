import React from 'react'
import { CheckCircle2, Cloud, Cpu, Download } from 'lucide-react'
import type { HubEngine, Job } from '@/types'
import { Badge, Button, ProgressBar } from '@/components/ui'
import { GEMINI_KEY_INPUT_ID, ProviderKeyForm } from './ProviderKeyForm'
import { isEngineReady, missingWeightsText, useEngineSetup } from './engineSetup'

interface Props {
  engines: HubEngine[]
  jobs: Job[]
  onRefresh: () => void
  onError: (msg: string) => void
}

/**
 * First-run choice shown on Home while no engine can synthesize yet:
 * connect Gemini TTS with a key, or install Kokoro locally in one click.
 */
export function Onboarding({ engines, jobs, onRefresh, onError }: Props) {
  const gemini = engines.find((e) => e.name === 'gemini-tts')
  const kokoro = engines.find((e) => e.name === 'kokoro')
  const setup = useEngineSetup(jobs, onRefresh, onError)
  const kokoroState = kokoro ? setup.stateFor(kokoro.name) : null
  // Install/download started elsewhere (e.g. Model Hub) still shows progress here
  const kokoroOtherJob = kokoro
    ? jobs.find(
        (j) =>
          (j.status === 'queued' || j.status === 'running') &&
          j.meta?.engine === kokoro.name &&
          (j.kind === 'engine_install' || j.kind === 'engine_download'),
      )
    : undefined
  const kokoroJob = kokoroState?.job ?? kokoroOtherJob

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-[13px] font-semibold text-[var(--fg)]">Pick a voice engine to start</h2>
        <p className="text-xs text-[var(--fg-muted)] mt-0.5">
          Nothing can speak yet. Choose one; you can add the other (and more) later in Model Hub.
        </p>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {/* Card 1: Gemini TTS */}
        <div className="rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)] p-4 space-y-3">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className="w-7 h-7 rounded-lg bg-[var(--cloud-soft)] text-[var(--cloud)] flex items-center justify-center">
                <Cloud className="w-4 h-4" />
              </div>
              <div>
                <div className="text-[13px] font-semibold text-[var(--fg)]">Connect Google AI Studio</div>
                <div className="text-[11px] text-[var(--fg-muted)]">Gemini TTS · cloud · style prompts</div>
              </div>
            </div>
            <Badge tone="cloud">Fastest start</Badge>
          </div>
          {gemini ? (
            gemini.auth_status?.configured ? (
              <div className="flex items-center gap-1.5 text-xs text-[var(--local)]">
                <CheckCircle2 className="w-3.5 h-3.5" /> Connected ({gemini.auth_status.masked})
              </div>
            ) : (
              <ProviderKeyForm
                engine={gemini}
                inputId={GEMINI_KEY_INPUT_ID}
                onSaved={() => onRefresh()}
                onError={onError}
              />
            )
          ) : (
            <div className="text-xs text-[var(--fg-muted)]">Gemini TTS connector isn't available in this build.</div>
          )}
        </div>

        {/* Card 2: Kokoro local */}
        <div className="rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)] p-4 space-y-3">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className="w-7 h-7 rounded-lg bg-[var(--local-soft)] text-[var(--local)] flex items-center justify-center">
                <Cpu className="w-4 h-4" />
              </div>
              <div>
                <div className="text-[13px] font-semibold text-[var(--fg)]">
                  Install {kokoro?.title?.replace(/\s*\(.*\)$/, '') || 'Kokoro 82M'}{' '}
                  <span className="font-mono text-[11px] font-normal text-[var(--fg-muted)]">
                    ({kokoro?.specs?.disk_size || '~353 MB'})
                  </span>
                </div>
                <div className="text-[11px] text-[var(--fg-muted)]">Runs offline on this Mac · {kokoro?.license || 'Apache-2.0'}</div>
              </div>
            </div>
            <Badge tone="local">Private</Badge>
          </div>
          {!kokoro ? (
            <div className="text-xs text-[var(--fg-muted)]">Kokoro isn't in the engine catalog.</div>
          ) : isEngineReady(kokoro) ? (
            <div className="flex items-center gap-1.5 text-xs text-[var(--local)]">
              <CheckCircle2 className="w-3.5 h-3.5" /> Installed and ready
            </div>
          ) : kokoroJob ? (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="text-[var(--fg)] font-medium">
                  {kokoroState ? `Step ${kokoroState.step}/${kokoroState.steps} · ` : ''}
                  {kokoroJob.kind === 'engine_download' ? 'Downloading weights' : 'Installing engine'}
                </span>
                <span className="font-mono tabular-nums text-[var(--fg-muted)]">
                  {kokoroJob.progress != null ? `${Math.round(kokoroJob.progress)}%` : '…'}
                </span>
              </div>
              <ProgressBar value={kokoroJob.progress} />
              <div className="text-[11px] font-mono text-[var(--fg-faint)] truncate" title={kokoroJob.message}>
                {kokoroJob.message || 'Starting…'}
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-[11px] text-[var(--fg-muted)] leading-snug">
                {kokoro.installed
                  ? `Engine installed; downloads the model weights${missingWeightsText(kokoro) ? ` (${missingWeightsText(kokoro)})` : ''}.`
                  : 'Creates an isolated environment under ~/.tts-takes/engines and downloads the model weights. Never touches your project folders.'}
              </p>
              <Button variant="primary" size="sm" onClick={() => void setup.start(kokoro)}>
                <Download className="w-3.5 h-3.5" />
                {kokoro.installed ? 'Download weights' : 'Install Kokoro'}
              </Button>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
