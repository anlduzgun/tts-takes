import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckCircle2,
  Cloud,
  Cpu,
  Download,
  ExternalLink,
  KeyRound,
  LayoutList,
  Play,
  Power,
  RefreshCw,
  Search,
  ShieldCheck,
  Table2,
  Trash2,
} from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine } from '@/lib/audioEngine'
import { onApp } from '@/lib/appEvents'
import type { HubEngine, Job } from '@/types'
import { EngineControls } from '@/components/EngineControls'
import { Badge, Button, Input, Modal, ProgressBar, SectionLabel, Textarea, cn } from '@/components/ui'
import { GEMINI_KEY_INPUT_ID, ProviderKeyForm, focusGeminiKeyInput } from '@/components/shell/ProviderKeyForm'
import { isEngineReady, missingWeightsText, useEngineSetup } from '@/components/shell/engineSetup'

interface Props {
  engines: HubEngine[]
  jobs: Job[]
  onRefresh: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}

type Filter = 'all' | 'local' | 'cloud' | 'turkish' | 'cloning' | 'style'
type TestResult = { ok: boolean; models: string[]; error?: string }

const ENGINE_JOB_KINDS = new Set(['engine_install', 'engine_download', 'engine_update'])

export function ModelHubView({ engines, jobs, onRefresh, onToast }: Props) {
  const [filter, setFilter] = useState<Filter>('all')
  const [viewMode, setViewMode] = useState<'sections' | 'compare'>('sections')
  const [search, setSearch] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [keyFormOpen, setKeyFormOpen] = useState<Record<string, boolean>>({})
  const [testResults, setTestResults] = useState<Record<string, TestResult>>({})
  const [testingName, setTestingName] = useState<string | null>(null)

  // Audition modal
  const [auditionEngine, setAuditionEngine] = useState<HubEngine | null>(null)
  const [auditionText, setAuditionText] = useState(
    'Every star you see in the night sky is a sun, sending light across billions of years.',
  )
  const [auditionSettings, setAuditionSettings] = useState<Record<string, unknown>>({})
  const [auditionBusy, setAuditionBusy] = useState(false)

  const onError = useCallback((msg: string) => onToast(msg, 'err'), [onToast])
  const setup = useEngineSetup(jobs, onRefresh, onError)

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return engines.filter((e) => {
      if (filter === 'local' && e.provider_type !== 'local') return false
      if (filter === 'cloud' && e.provider_type !== 'cloud') return false
      if (filter === 'turkish' && (!e.specs?.turkish || e.specs.turkish === 'none')) return false
      if (filter === 'cloning' && !e.specs?.cloning) return false
      if (filter === 'style' && !e.specs?.style_prompt) return false
      if (q) {
        const hay = `${e.name} ${e.title} ${e.about} ${(e.specs?.tags || []).join(' ')} ${e.languages.join(' ')}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [engines, filter, search])

  const ready = useMemo(() => filtered.filter(isEngineReady), [filtered])
  const oneClick = useMemo(() => filtered.filter((e) => e.runnable && !isEngineReady(e)), [filtered])
  const catalog = useMemo(() => filtered.filter((e) => !e.runnable), [filtered])
  const runningCount = useMemo(() => engines.filter((e) => e.running).length, [engines])

  const focusGemini = useCallback(() => {
    setViewMode('sections')
    setFilter('all')
    setSearch('')
    setKeyFormOpen((p) => ({ ...p, 'gemini-tts': true }))
    window.setTimeout(() => {
      if (!focusGeminiKeyInput()) {
        document.getElementById('hub-card-gemini-tts')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }
    }, 60)
  }, [])

  useEffect(() => onApp('tts:focus-gemini-key', focusGemini), [focusGemini])

  const activeJobFor = (engineName: string) =>
    jobs.find(
      (j) => (j.status === 'queued' || j.status === 'running') && j.meta?.engine === engineName && ENGINE_JOB_KINDS.has(j.kind),
    )

  const handleTestProvider = async (eng: HubEngine) => {
    setTestingName(eng.name)
    try {
      const res = await api.testProvider(eng.name)
      setTestResults((p) => ({ ...p, [eng.name]: res }))
      if (!res.ok) onToast(res.error || 'Connection failed', 'err')
    } catch (e) {
      onToast((e as Error).message, 'err')
    } finally {
      setTestingName(null)
    }
  }

  const openAudition = (eng: HubEngine) => {
    setAuditionEngine(eng)
    setAuditionSettings({ ...eng.defaults })
  }

  const runAudition = async () => {
    if (!auditionEngine) return
    setAuditionBusy(true)
    try {
      const job = await api.audition({ engine: auditionEngine.name, text: auditionText, settings: auditionSettings })
      const started = Date.now()
      while (Date.now() - started < 90000) {
        await new Promise((r) => setTimeout(r, 400))
        const done = (await api.listJobs()).jobs.find((j) => j.id === job.id)
        if (done?.status === 'done') {
          const res = done.result as { id: string; url: string; dur?: number; lufs?: number; peak_db?: number; outline?: number[] }
          audioEngine.play({
            id: res.id,
            title: `${auditionEngine.title} · Audition`,
            subtitle: String(auditionSettings.voice || auditionEngine.name),
            engine: auditionEngine.name,
            providerType: auditionEngine.provider_type,
            url: res.url,
            dur: res.dur,
            lufs: res.lufs,
            peakDb: res.peak_db,
            outline: res.outline,
          })
          break
        }
        if (done?.status === 'failed') throw new Error(done.error || 'Audition failed')
      }
    } catch (e) {
      onToast((e as Error).message, 'err')
    } finally {
      setAuditionBusy(false)
    }
  }

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn()
      onRefresh()
    } catch (e) {
      onToast((e as Error).message, 'err')
    }
  }

  // ---------- Pieces ----------

  const metaLine = (eng: HubEngine) => {
    const bits = [
      eng.specs?.params,
      eng.specs?.disk_size,
      eng.voices.length > 0 ? `${eng.voices.length} voices` : eng.specs?.cloning ? 'zero-shot clone' : null,
      eng.languages.length ? eng.languages.slice(0, 4).join(' ') + (eng.languages.length > 4 ? ` +${eng.languages.length - 4}` : '') : null,
    ].filter(Boolean)
    return <div className="text-[11px] font-mono tabular-nums text-[var(--fg-faint)] truncate">{bits.join(' · ')}</div>
  }

  const titleRow = (eng: HubEngine, extra?: React.ReactNode) => {
    const isCloud = eng.provider_type === 'cloud'
    return (
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            {isCloud ? (
              <Cloud className="w-3.5 h-3.5 text-[var(--cloud)] shrink-0" />
            ) : (
              <Cpu className="w-3.5 h-3.5 text-[var(--local)] shrink-0" />
            )}
            <h3 className="text-[13px] font-semibold text-[var(--fg)] truncate">{eng.title}</h3>
            {eng.running && <Badge tone="local">In memory</Badge>}
            {extra}
          </div>
        </div>
        {eng.specs?.homepage && (
          <a
            href={eng.specs.homepage}
            target="_blank"
            rel="noreferrer"
            className="p-1 rounded-md text-[var(--fg-faint)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] shrink-0"
            title="Model homepage"
          >
            <ExternalLink className="w-3.5 h-3.5" />
          </a>
        )}
      </div>
    )
  }

  const jobProgress = (job: Job, prefix?: string) => (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-[11px]">
        <span className="font-medium text-[var(--fg)] truncate">
          {prefix}
          {job.label}
        </span>
        <span className="font-mono tabular-nums text-[var(--fg-muted)]">
          {job.progress != null ? `${Math.round(job.progress)}%` : '…'}
        </span>
      </div>
      <ProgressBar value={job.progress} />
      <div className="text-[11px] font-mono text-[var(--fg-faint)] truncate" title={job.message}>
        {job.message || 'Starting…'}
      </div>
    </div>
  )

  const renderReadyCard = (eng: HubEngine) => {
    const isCloud = eng.provider_type === 'cloud'
    const job = activeJobFor(eng.name)
    const testRes = testResults[eng.name]
    const auth = eng.auth_status
    return (
      <div
        key={eng.name}
        id={`hub-card-${eng.name}`}
        className={cn(
          'rounded-xl bg-[var(--bg-elevated)] p-3.5 space-y-2.5 border',
          eng.running ? 'border-[var(--local)]/45' : 'border-transparent',
        )}
      >
        {titleRow(eng)}
        {metaLine(eng)}

        {isCloud && auth?.configured && (
          <div className="flex items-center gap-1.5 text-[11px] text-[var(--fg-muted)]">
            <CheckCircle2 className="w-3 h-3 text-[var(--local)]" />
            <span className="font-mono">{auth.masked}</span>
            <span className="text-[var(--fg-faint)]">· {auth.source}</span>
          </div>
        )}
        {isCloud && auth?.configured && !auth.consent && (
          <label className="flex items-start gap-2 text-[11px] text-[var(--warn)] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={false}
              onChange={() => void act(() => api.setProviderConsent(eng.name, true))}
              className="mt-0.5 accent-[var(--accent)]"
            />
            <span>Allow sending synthesized text to {eng.title} (required before it can run).</span>
          </label>
        )}

        {isCloud && keyFormOpen[eng.name] && (
          <ProviderKeyForm
            engine={eng}
            inputId={eng.name === 'gemini-tts' ? GEMINI_KEY_INPUT_ID : undefined}
            onSaved={() => {
              setKeyFormOpen((p) => ({ ...p, [eng.name]: false }))
              onRefresh()
              void handleTestProvider(eng)
            }}
            onError={onError}
          />
        )}

        {testRes && (
          <div
            className={cn(
              'text-[11px] font-mono truncate',
              testRes.ok ? 'text-[var(--local)]' : 'text-[var(--danger)]',
            )}
            title={testRes.ok ? testRes.models.join(', ') : testRes.error}
          >
            {testRes.ok ? `Verified · ${testRes.models.length ? testRes.models.join(', ') : 'key valid'}` : testRes.error}
          </div>
        )}

        {job && jobProgress(job)}

        <div className="flex items-center gap-1.5 pt-0.5">
          <Button size="xs" variant="primary" onClick={() => openAudition(eng)}>
            <Play className="w-3 h-3" /> Audition
          </Button>
          {isCloud ? (
            <>
              <Button size="xs" variant="ghost" disabled={testingName === eng.name} onClick={() => void handleTestProvider(eng)}>
                <ShieldCheck className="w-3 h-3" /> {testingName === eng.name ? 'Testing…' : 'Test'}
              </Button>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => setKeyFormOpen((p) => ({ ...p, [eng.name]: !p[eng.name] }))}
              >
                <KeyRound className="w-3 h-3" /> Replace key
              </Button>
              {auth?.configured && !String(auth.source || '').startsWith('env') && (
                <Button
                  size="xs"
                  variant="ghost"
                  className="ml-auto"
                  title="Remove stored key"
                  onClick={() => void act(() => api.deleteProviderSecret(eng.name))}
                >
                  <Trash2 className="w-3 h-3 text-[var(--danger)]" />
                </Button>
              )}
            </>
          ) : (
            <>
              {eng.running && (
                <Button size="xs" variant="ghost" onClick={() => void act(() => api.stopEngine(eng.name))}>
                  <Power className="w-3 h-3" /> Stop
                </Button>
              )}
              {!eng.builtin && eng.venv_dir && (
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={Boolean(job)}
                  title="Update engine packages"
                  onClick={() => void act(() => api.updateEngine(eng.name))}
                >
                  <RefreshCw className="w-3 h-3" /> Update
                </Button>
              )}
              {!eng.builtin && eng.venv_dir && (
                <Button
                  size="xs"
                  variant="ghost"
                  className="ml-auto"
                  disabled={Boolean(job)}
                  title="Remove engine environment (cached weights are kept)"
                  onClick={() => void act(() => api.removeEngine(eng.name))}
                >
                  <Trash2 className="w-3 h-3 text-[var(--danger)]" />
                </Button>
              )}
            </>
          )}
        </div>
      </div>
    )
  }

  const renderOneClickCard = (eng: HubEngine) => {
    const isCloud = eng.provider_type === 'cloud'
    const setupState = setup.stateFor(eng.name)
    const job = setupState?.job ?? activeJobFor(eng.name)
    const isConfirming = confirming === eng.name
    const weights = missingWeightsText(eng)
    const needsInstall = !eng.installed
    const sizeText = needsInstall ? eng.specs?.disk_size || weights || 'unknown size' : weights || eng.specs?.disk_size || 'unknown size'

    return (
      <div
        key={eng.name}
        id={`hub-card-${eng.name}`}
        className="rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)] p-3.5 space-y-2.5 flex flex-col"
      >
        {titleRow(eng, !isCloud && eng.installed ? <Badge tone="warn">Weights missing</Badge> : undefined)}
        {metaLine(eng)}
        <p className="text-xs text-[var(--fg-muted)] leading-relaxed line-clamp-2" title={eng.about}>
          {eng.about}
        </p>

        {isCloud ? (
          <ProviderKeyForm
            engine={eng}
            inputId={eng.name === 'gemini-tts' ? GEMINI_KEY_INPUT_ID : undefined}
            onSaved={() => {
              onRefresh()
              void handleTestProvider(eng)
            }}
            onError={onError}
          />
        ) : job ? (
          jobProgress(job, setupState ? `Step ${setupState.step}/${setupState.steps} · ` : undefined)
        ) : isConfirming ? (
          <div className="rounded-lg bg-[var(--bg-subtle)] p-3 space-y-2 text-xs">
            <div className="text-[var(--fg)] font-medium">
              {needsInstall ? `Install ${eng.title}?` : `Download ${eng.title} weights?`}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px]">
              <dt className="text-[var(--fg-faint)]">Size</dt>
              <dd className="font-mono tabular-nums text-[var(--fg)]">
                {sizeText}
                {needsInstall && weights && eng.specs?.disk_size && (
                  <span className="text-[var(--fg-faint)]"> (incl. weights {weights})</span>
                )}
              </dd>
              <dt className="text-[var(--fg-faint)]">License</dt>
              <dd className="text-[var(--fg)]">{eng.license || '—'}</dd>
              <dt className="text-[var(--fg-faint)]">Where</dt>
              <dd className="font-mono text-[var(--fg-muted)] truncate" title={eng.model_dir || undefined}>
                {needsInstall ? `~/.tts-takes/engines/${eng.name}` : eng.model_dir || '~/.cache'}
              </dd>
            </dl>
            <div className="text-[11px] text-[var(--fg-faint)]">
              {needsInstall
                ? 'Isolated Python env via uv, then the model weights. Never touches your project folders.'
                : 'One shared copy for all projects.'}
            </div>
            <div className="flex items-center gap-1.5 pt-0.5">
              <Button
                size="xs"
                variant="primary"
                onClick={() => {
                  setConfirming(null)
                  void setup.start(eng)
                }}
              >
                <Download className="w-3 h-3" /> {needsInstall ? 'Confirm install' : 'Confirm download'}
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setConfirming(null)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-2 mt-auto pt-0.5">
            <Button size="xs" variant="secondary" onClick={() => setConfirming(eng.name)}>
              <Download className="w-3 h-3" />
              {needsInstall ? 'Install' : 'Download weights'}
              <span className="font-mono tabular-nums text-[var(--fg-faint)]">{sizeText}</span>
            </Button>
            <span className="text-[11px] text-[var(--fg-faint)] truncate">{eng.license}</span>
          </div>
        )}
      </div>
    )
  }

  const statusCell = (e: HubEngine) => {
    if (!e.runnable) {
      return <span className="text-[11px] text-[var(--fg-faint)]">{e.availability === 'connector_roadmap' ? 'Connector slot' : 'Preview'}</span>
    }
    if (isEngineReady(e)) {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] text-[var(--local)]">
          <CheckCircle2 className="w-3 h-3" /> Ready
        </span>
      )
    }
    if (e.provider_type === 'cloud') {
      return (
        <Button size="xs" variant="primary" onClick={focusGemini}>
          Connect Key
        </Button>
      )
    }
    return (
      <Button
        size="xs"
        variant="secondary"
        onClick={() => {
          setViewMode('sections')
          setConfirming(e.name)
          window.setTimeout(
            () => document.getElementById(`hub-card-${e.name}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }),
            60,
          )
        }}
      >
        <Download className="w-3 h-3" /> {e.installed ? 'Weights' : 'Install'}
      </Button>
    )
  }

  const compareTable = (rows: HubEngine[]) => (
    <div className="overflow-x-auto rounded-xl bg-[var(--bg-elevated)]">
      <table className="w-full text-left text-xs border-collapse">
        <thead>
          <tr className="text-[11px] text-[var(--fg-faint)] border-b border-[var(--border)]">
            <th className="py-2 px-3 font-medium">Name</th>
            <th className="py-2 px-3 font-medium">Provider</th>
            <th className="py-2 px-3 font-medium">Params</th>
            <th className="py-2 px-3 font-medium">Size</th>
            <th className="py-2 px-3 font-medium">Languages</th>
            <th className="py-2 px-3 font-medium">License</th>
            <th className="py-2 px-3 font-medium">Cloning / Style</th>
            <th className="py-2 px-3 font-medium text-right">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((e) => (
            <tr key={e.name} className="border-b border-[var(--border)]/60 last:border-0 hover:bg-[var(--bg-subtle)]/50">
              <td className="py-2 px-3">
                <div className="flex items-center gap-1.5">
                  <span className="font-medium text-[var(--fg)]">{e.title}</span>
                  {e.specs?.homepage && (
                    <a href={e.specs.homepage} target="_blank" rel="noreferrer" className="text-[var(--fg-faint)] hover:text-[var(--fg)]">
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                </div>
              </td>
              <td className="py-2 px-3 whitespace-nowrap">
                <span className={cn('text-[11px]', e.provider_type === 'cloud' ? 'text-[var(--cloud)]' : 'text-[var(--local)]')}>
                  {e.provider_type === 'cloud' ? 'Cloud API' : 'Local · open'}
                </span>
              </td>
              <td className="py-2 px-3 font-mono text-[11px] tabular-nums text-[var(--fg)] whitespace-nowrap">{e.specs?.params || '—'}</td>
              <td className="py-2 px-3 font-mono text-[11px] tabular-nums text-[var(--fg-muted)] whitespace-nowrap">
                {e.specs?.disk_size || '—'}
                {e.specs?.ram_min_gb ? ` · ${e.specs.ram_min_gb} GB RAM` : ''}
              </td>
              <td className="py-2 px-3 font-mono text-[11px] text-[var(--fg-muted)] max-w-[200px]" title={e.languages.join(', ')}>
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="truncate">
                    {e.languages.length ? e.languages.slice(0, 4).join(' ') + (e.languages.length > 4 ? ` +${e.languages.length - 4}` : '') : '—'}
                  </span>
                  {e.specs?.turkish === 'native' && (
                    <Badge tone="local" className="shrink-0">
                      TR
                    </Badge>
                  )}
                </div>
              </td>
              <td className="py-2 px-3 text-[11px] text-[var(--fg-muted)] max-w-[140px] truncate" title={e.license}>
                {e.license || '—'}
              </td>
              <td className="py-2 px-3 text-[11px] text-[var(--fg-muted)] whitespace-nowrap">
                {[e.specs?.cloning && 'Clone', e.specs?.style_prompt && 'Style'].filter(Boolean).join(' · ') || '—'}
              </td>
              <td className="py-2 px-3 text-right whitespace-nowrap">{statusCell(e)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )

  const sectionHeader = (label: string, count: number, hint?: string) => (
    <div className="flex items-baseline gap-2">
      <SectionLabel>{label}</SectionLabel>
      <span className="text-[11px] font-mono tabular-nums text-[var(--fg-faint)]">{count}</span>
      {hint && <span className="text-[11px] text-[var(--fg-faint)]">· {hint}</span>}
    </div>
  )

  return (
    <div className="max-w-6xl mx-auto p-6 space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[var(--fg)] tracking-tight">Model Hub</h1>
          <p className="text-xs text-[var(--fg-muted)] mt-0.5">
            Local open-source engines run on this Mac; cloud providers need an API key.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {runningCount > 0 && (
            <Button variant="ghost" size="sm" onClick={() => void act(() => api.stopEngine('all'))}>
              <Power className="w-3.5 h-3.5" />
              Stop all in memory ({runningCount})
            </Button>
          )}
          <div className="inline-flex rounded-lg bg-[var(--bg-subtle)] p-0.5">
            {[
              { id: 'sections' as const, label: 'Overview', icon: LayoutList },
              { id: 'compare' as const, label: 'Compare all', icon: Table2 },
            ].map((v) => (
              <button
                key={v.id}
                onClick={() => setViewMode(v.id)}
                aria-pressed={viewMode === v.id}
                className={cn(
                  'px-2.5 py-1 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer',
                  viewMode === v.id ? 'bg-[var(--bg-elevated)] text-[var(--fg)] shadow-xs' : 'text-[var(--fg-muted)] hover:text-[var(--fg)]',
                )}
              >
                <v.icon className="w-3.5 h-3.5" />
                {v.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Filters & Search */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1">
          {[
            { id: 'all' as const, label: 'All' },
            { id: 'local' as const, label: 'Local' },
            { id: 'cloud' as const, label: 'Cloud' },
            { id: 'turkish' as const, label: 'Turkish' },
            { id: 'cloning' as const, label: 'Cloning' },
            { id: 'style' as const, label: 'Style prompt' },
          ].map((f) => (
            <button
              key={f.id}
              onClick={() => setFilter(f.id)}
              aria-pressed={filter === f.id}
              className={cn(
                'px-2.5 py-1 rounded-full text-xs font-medium transition-colors cursor-pointer',
                filter === f.id
                  ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
        <div className="w-64 relative">
          <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--fg-faint)]" />
          <Input placeholder="Search models, languages, tags…" value={search} onChange={(e) => setSearch(e.target.value)} className="pl-8" />
        </div>
      </div>

      {viewMode === 'compare' ? (
        filtered.length > 0 ? (
          compareTable(filtered)
        ) : (
          <div className="text-xs text-[var(--fg-muted)] py-8 text-center">No models match.</div>
        )
      ) : (
        <>
          {/* 1. Ready to Run */}
          <section className="space-y-2.5">
            {sectionHeader('Ready to run', ready.length)}
            {ready.length === 0 ? (
              <div className="text-xs text-[var(--fg-muted)] rounded-xl bg-[var(--bg-subtle)]/50 px-4 py-3">
                Nothing is ready yet. Install a local engine or connect a cloud key below.
              </div>
            ) : (
              <div
                className={cn(
                  'grid grid-cols-1 gap-3 items-start',
                  ready.length >= 3 ? 'md:grid-cols-2 xl:grid-cols-3' : 'md:grid-cols-2',
                )}
              >
                {ready.map((e) => renderReadyCard(e))}
              </div>
            )}
          </section>

          {/* 2. One Click Away */}
          {oneClick.length > 0 && (
            <section className="space-y-2.5">
              {sectionHeader('One click away', oneClick.length, 'installs ask before downloading anything')}
              <div
                className={cn(
                  'grid grid-cols-1 gap-3 items-start',
                  oneClick.length >= 3 ? 'md:grid-cols-2 xl:grid-cols-3' : 'md:grid-cols-2',
                )}
              >
                {oneClick.map((e) => renderOneClickCard(e))}
              </div>
            </section>
          )}

          {/* 3. Discovery Catalog */}
          {catalog.length > 0 && (
            <section className="space-y-2.5">
              {sectionHeader('Discovery catalog', catalog.length, 'not installable yet; add an adapter via `tts-takes engine add`')}
              {compareTable(catalog)}
            </section>
          )}

          {filtered.length === 0 && <div className="text-xs text-[var(--fg-muted)] py-8 text-center">No models match.</div>}
        </>
      )}

      {/* Audition Modal */}
      <Modal
        open={auditionEngine !== null}
        onClose={() => setAuditionEngine(null)}
        title={auditionEngine ? `Audition · ${auditionEngine.title}` : 'Audition'}
        subtitle="Synthesize a short sample and play it in the transport bar."
        footer={
          <>
            <Button variant="ghost" onClick={() => setAuditionEngine(null)}>
              Close
            </Button>
            <Button variant="primary" disabled={auditionBusy || !auditionText.trim()} onClick={() => void runAudition()}>
              <Play className="w-3.5 h-3.5" />
              {auditionBusy ? 'Synthesizing…' : 'Generate & Play'}
            </Button>
          </>
        }
      >
        {auditionEngine && (
          <div className="space-y-4">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg)]">Sample sentence</label>
              <Textarea rows={2} value={auditionText} onChange={(e) => setAuditionText(e.target.value)} />
            </div>
            <EngineControls engine={auditionEngine} settings={auditionSettings} onChange={setAuditionSettings} />
          </div>
        )}
      </Modal>
    </div>
  )
}
