import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckCircle2,
  Cloud,
  Cpu,
  Download,
  ExternalLink,
  HardDrive,
  KeyRound,
  LayoutList,
  Power,
  Loader2,
  Pause,
  Play,
  ChevronDown,
  RefreshCw,
  Search,
  ShieldCheck,
  Table2,
  Trash2,
} from 'lucide-react'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { api } from '@/lib/api'
import { diskFootprint, formatBytes, shortenHome } from '@/lib/bytes'
import {
  deleteNeedsSharedCache,
  deletionSummary,
  setupDestination,
  setupSizeText,
  weightsLocationNote,
} from '@/lib/engineState'
import type { ActiveTrack, DeleteWeightsResult, HubEngine, Job } from '@/types'
import { Badge, Button, Input, ProgressBar, SectionLabel, cn } from '@/components/ui'
import { ProviderKeyForm } from '@/components/shell/ProviderKeyForm'
import { SetupProgress } from '@/components/shell/SetupProgress'
import { formatMemory, isEngineReady, missingWeightsText, useEngineSetup } from '@/components/shell/engineSetup'

interface Props {
  engines: HubEngine[]
  jobs: Job[]
  onRefresh: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}

type Filter = 'all' | 'local' | 'cloud' | 'cloning' | 'style'
type TestResult = { ok: boolean; models: string[]; error?: string }

// Installed engines can retain the homepage from an older copy of engine.toml.
function modelHomepage(url: string) {
  return url.replace(/^https:\/\/github\.com\/rhasspy\/piper\/?$/, 'https://github.com/OHF-Voice/piper1-gpl')
}

const languageNames = new Intl.DisplayNames(['en'], { type: 'language' })

function languageList(engine: HubEngine) {
  return engine.languages.map((code) => {
    try {
      return languageNames.of(code) || code
    } catch {
      return code // Catalog entries can also describe coverage, e.g. "30+ languages".
    }
  }).sort()
}

function languageSummary(engine: HubEngine) {
  const languages = languageList(engine)
  return languages.length <= 2
    ? languages.join(', ')
    : languages.find((name) => name.includes('languages')) || 'Multilingual'
}

const ENGINE_JOB_KINDS = new Set(['engine_setup', 'engine_install', 'engine_download', 'engine_update'])

const SAMPLE = 'A quiet morning, a cup of coffee, and a new story to tell.'

function VoicePreview({ engine, jobs }: { engine: HubEngine; jobs: Job[] }) {
  const [request, setRequest] = useState<Job | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [track, setTrack] = useState<ActiveTrack | null>(null)
  const cloud = engine.provider_type === 'cloud'
  const playing = useAudioSelector(s => Boolean(track && track.id === s.track?.id && s.playing))
  const job = request && (jobs.find(j => j.id === request.id) ?? request)

  useEffect(() => {
    if (!job || job.status === 'queued' || job.status === 'running') return
    setRequest(null)
    const result = job.result as { url?: string; dur?: number; outline?: number[]; lufs?: number; peak_db?: number } | null
    if (job.status !== 'done' || !result?.url) {
      setError(job.error || 'Preview unavailable. Try again.')
      return
    }
    const clip: ActiveTrack = {
      id: 'preview:' + result.url, url: result.url, title: engine.title, subtitle: 'Voice preview',
      dur: result.dur, outline: result.outline, lufs: result.lufs, peakDb: result.peak_db,
    }
    setTrack(clip)
    // Do not interrupt other audio started while the model was loading.
    if (!audioEngine.getSnapshot().playing) audioEngine.play(clip)
  }, [job, engine.title])

  const start = async () => {
    if (starting || request) return
    if (track) return audioEngine.play(track)
    if (cloud && !confirm) return setConfirm(true)
    setConfirm(false)
    setStarting(true)
    setError('')
    try {
      setRequest(await api.audition({ engine: engine.name, text: SAMPLE, settings: {}, seed: 7 }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setStarting(false)
    }
  }
  const pending = starting || Boolean(request)
  return (
    <div className="flex flex-wrap items-center gap-2">
      {confirm && <div className="basis-full text-xs leading-relaxed">
        Send “{SAMPLE}” to {engine.title}? Provider charges may apply.
      </div>}
      <Button variant="ghost" className="text-[var(--accent)] bg-[var(--accent-soft)] rounded-full"
        onClick={() => void start()} disabled={pending || (cloud && !engine.auth_status?.consent)} title={SAMPLE}>
        {pending ? <Loader2 size={14} className="animate-spin" /> : playing ? <Pause size={13} /> : <Play size={13} fill="currentColor" />}
        {pending ? 'Preparing…' : confirm ? 'Send sample' : playing ? 'Pause' : 'Preview'}
      </Button>
      {confirm && <Button variant="ghost" onClick={() => setConfirm(false)}>Cancel</Button>}
      {error && <span role="alert" className="text-xs text-[var(--danger)] break-words">{error}</span>}
    </div>
  )
}

type Kept = DeleteWeightsResult['kept']

export function ModelHubView({ engines, jobs, onRefresh, onToast }: Props) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [filter, setFilter] = useState<Filter>('all')
  const [viewMode, setViewMode] = useState<'sections' | 'compare'>('sections')
  const [search, setSearch] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [keyFormOpen, setKeyFormOpen] = useState<Record<string, boolean>>({})
  const [testResults, setTestResults] = useState<Record<string, TestResult>>({})
  const [testingName, setTestingName] = useState<string | null>(null)
  // Two-step Uninstall on Ready cards, and folders an uninstall left in place (shared HF cache)
  const [confirmUninstall, setConfirmUninstall] = useState<string | null>(null)
  const [includeSharedHf, setIncludeSharedHf] = useState(false)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [kept, setKept] = useState<Record<string, Kept>>({})

  const onError = useCallback((msg: string) => onToast(msg, 'err'), [onToast])
  const setup = useEngineSetup(jobs, onRefresh, onError)

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return engines.filter((e) => {
      if (filter === 'local' && e.provider_type !== 'local') return false
      if (filter === 'cloud' && e.provider_type !== 'cloud') return false
      if (filter === 'cloning' && !e.specs?.cloning) return false
      if (filter === 'style' && !e.specs?.style_prompt) return false
      if (q) {
        const hay = `${e.name} ${e.title} ${e.about} ${(e.specs?.tags || []).join(' ')} ${e.languages.join(' ')} ${languageList(e).join(' ')}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [engines, filter, search])

  const ready = useMemo(() => filtered.filter(isEngineReady), [filtered])
  const oneClick = useMemo(() => filtered.filter((e) => e.runnable && !isEngineReady(e)), [filtered])
  const catalog = useMemo(() => filtered.filter((e) => !e.runnable), [filtered])
  const runningCount = useMemo(() => engines.filter((e) => e.running).length, [engines])

  const focusProvider = (name: string) => {
    setViewMode('sections')
    setKeyFormOpen((prev) => ({ ...prev, [name]: true }))
    requestAnimationFrame(() => {
      const card = document.getElementById(`hub-card-${name}`)
      card?.scrollIntoView({ block: 'center' })
      card?.querySelector('input')?.focus({ preventScroll: true })
    })
  }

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

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn()
      onRefresh()
    } catch (e) {
      onToast((e as Error).message, 'err')
    }
  }

  const rememberKept = (name: string, items: Kept | undefined) =>
    setKept((p) => {
      const next = { ...p }
      if (items?.length) next[name] = items
      else delete next[name]
      return next
    })

  /** Follow-up button on `keptNote` to remove a shared Hugging Face cache folder left behind after uninstall. */
  const deleteKeptShared = async (eng: HubEngine) => {
    setDeleting(eng.name)
    try {
      const r = await api.deleteEngineWeights(eng.name, true)
      onToast(deletionSummary(eng.title, r))
      rememberKept(eng.name, r.kept)
      onRefresh()
    } catch (e) {
      onToast((e as Error).message, 'err')
    } finally {
      setDeleting(null)
    }
  }

  /** Remove the isolated environment and weights (plus shared HF cache when opted in). */
  const uninstall = async (eng: HubEngine, deleteSharedHf: boolean) => {
    setDeleting(eng.name)
    try {
      const r = await api.removeEngine(eng.name, true, deleteSharedHf)
      onToast(
        deletionSummary(eng.title, r.weights, {
          uninstalled: true,
          extraFreedBytes: r.venv_removed ? eng.venv_bytes ?? 0 : 0,
        }),
      )
      rememberKept(eng.name, r.weights?.kept)
      onRefresh()
    } catch (e) {
      onToast((e as Error).message, 'err')
    } finally {
      setDeleting(null)
      setConfirmUninstall(null)
      setIncludeSharedHf(false)
    }
  }

  // ---------- Pieces ----------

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
            <h3 className="text-[15px] font-semibold text-[var(--fg)] break-words">{eng.title}</h3>

            {eng.running && (
              <Badge tone="local">
                In memory
                {eng.running_rss_mb != null && (
                  <span className="font-mono tabular-nums"> · {formatMemory(eng.running_rss_mb)}</span>
                )}
              </Badge>
            )}
            {extra}
          </div>
        </div>
        {eng.specs?.homepage && (
          <a
            href={modelHomepage(eng.specs.homepage)}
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

  /** "353 MB weights · 130 MB env · in legacy cache ~/.cache/tts-takes/kokoro"; click opens the weights folder. */
  const storageRow = (eng: HubEngine) => {
    const footprint = diskFootprint(eng.weights_bytes, eng.venv_bytes)
    const where = weightsLocationNote(eng.weights_location, eng.weights_path)
    if (!footprint && !where) return null
    const path = eng.weights_path
    return (
      <button
        type="button"
        disabled={!path}
        onClick={() => path && void api.revealFs(path).catch((e: Error) => onToast(e.message, 'err'))}
        title={path ? `Open ${path}` : undefined}
        className="flex items-center gap-1.5 min-w-0 max-w-full text-[11px] text-[var(--fg-muted)] enabled:hover:text-[var(--fg)] enabled:cursor-pointer text-left"
      >
        <HardDrive className="w-3 h-3 shrink-0 text-[var(--fg-faint)]" />
        <span className="min-w-0">
          {footprint && <span className="block tabular-nums">{footprint}</span>}
          {where && <span className="block truncate" title={where}>{where}</span>}
        </span>
      </button>
    )
  }

  /** Second step of Uninstall: removes environment + weights, with an opt-in checkbox for shared HF cache. */
  const uninstallConfirm = (eng: HubEngine) => {
    const weights = eng.weights_bytes ?? 0
    const envBytes = eng.venv_bytes ?? 0
    const shared = deleteNeedsSharedCache(eng.weights_location)
    const busy = deleting === eng.name
    const freeing = shared ? envBytes + (includeSharedHf ? weights : 0) : envBytes + weights
    const question =
      shared && !includeSharedHf
        ? `Uninstall environment${freeing > 0 ? ` (${formatBytes(freeing)})` : ''}?`
        : `Uninstall environment + weights${freeing > 0 ? ` (${formatBytes(freeing)})` : ''}?`
    return (
      <div className="rounded-lg bg-[var(--bg-subtle)] px-2.5 py-2 space-y-2">
        <div className="flex items-center gap-1.5">
          <span className="text-[11px] text-[var(--fg)] truncate mr-auto" title={question}>
            {question}
          </span>
          <Button
            size="xs"
            variant="danger"
            disabled={busy}
            onClick={() => void uninstall(eng, shared && includeSharedHf)}
          >
            {busy ? 'Removing…' : 'Uninstall'}
          </Button>
          <Button
            size="xs"
            variant="ghost"
            disabled={busy}
            onClick={() => {
              setConfirmUninstall(null)
              setIncludeSharedHf(false)
            }}
          >
            Keep
          </Button>
        </div>
        {shared && weights > 0 && (
          <label className="flex items-center gap-1.5 text-[11px] text-[var(--fg-muted)] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={includeSharedHf}
              disabled={busy}
              onChange={(e) => setIncludeSharedHf(e.target.checked)}
              className="accent-[var(--danger)]"
            />
            <span>Also delete {formatBytes(weights)} from shared Hugging Face cache</span>
          </label>
        )}
      </div>
    )
  }

  /** Folders an uninstall left in place (a shared HF cache copy), with an opt-in follow-up. */
  const keptNote = (eng: HubEngine) => {
    const items = kept[eng.name]
    if (!items?.length) return null
    return (
      <div className="rounded-lg bg-[var(--bg-subtle)] px-2.5 py-2 space-y-1.5 text-[11px] text-[var(--fg-muted)]">
        {items.map((k) => (
          <div key={k.path} className="truncate" title={`${k.path}: ${k.reason}`}>
            Kept <span className="font-mono">{shortenHome(k.path)}</span> · {k.reason}
          </div>
        ))}
        <div className="flex items-center gap-1.5">
          <Button size="xs" variant="danger" disabled={deleting === eng.name} onClick={() => void deleteKeptShared(eng)}>
            <Trash2 className="w-3 h-3" /> Also delete from shared HF cache
          </Button>
          <Button size="xs" variant="ghost" onClick={() => rememberKept(eng.name, undefined)}>
            Dismiss
          </Button>
        </div>
      </div>
    )
  }

  const detailsButton = (eng: HubEngine) => (
    <Button variant="ghost" aria-expanded={!!expanded[eng.name]} title="Model details and management"
      onClick={() => setExpanded(prev => ({ ...prev, [eng.name]: !prev[eng.name] }))}>
      Details <ChevronDown size={14} className={expanded[eng.name] ? 'rotate-180' : ''} />
    </Button>
  )

  const modelInfo = (eng: HubEngine) => {
    const specs = eng.specs
    const local = eng.provider_type === 'local'
    const voices = eng.controls?.ref?.kind === 'ref'
      ? 'Built-in + references'
      : eng.voices.length ? String(eng.voices.length) : specs?.cloning ? 'Reference audio' : null
    const stats = [
      ['Parameters', specs?.params],
      ['Min. RAM', specs?.ram_min_gb && specs.ram_min_gb + ' GB'],
      ['Voices', voices],
    ].filter(([, value]) => value)
    const rows = [
      ['Languages', languageList(eng).join(', ')],
      ['Speed', specs?.speed_note],
      ['Model size', local && specs?.disk_size],
      ['On disk', local && storageRow(eng)],
      [
        'Internet',
        local && eng.internet && (eng.internet.blocked ? `None while it runs (${eng.internet.how})` : `Allowed: ${eng.internet.how}`),
      ],
      ['Pricing', specs?.pricing_note],
      ['Watermark', specs?.watermark && specs.watermark !== 'None' && specs.watermark],
      ['License', eng.license],
    ] as const
    return (
      <div className="space-y-3 text-xs">
        {stats.length > 0 && (
          <dl className="flex rounded-lg bg-[var(--bg-subtle)] py-3">
            {stats.map(([label, value]) => (
              <div key={label} className="flex-1 min-w-0 px-2 text-center border-l first:border-0">
                <dt className="text-[11px] leading-4 text-[var(--fg-muted)]">{label}</dt>
                <dd className="mt-1 font-semibold tabular-nums text-[var(--fg)] break-words">{value}</dd>
              </div>
            ))}
          </dl>
        )}
        <dl>
          {rows.map(([label, value]) => value ? (
            <div key={label} className="grid grid-cols-[5rem_minmax(0,1fr)] gap-2 py-2 border-b last:border-0 leading-5">
              <dt className="text-[var(--fg-muted)]">{label}</dt>
              <dd className="min-w-0 text-[var(--fg)] [overflow-wrap:anywhere]">{value}</dd>
            </div>
          ) : null)}
        </dl>
        {eng.about && (
          <details className="text-[var(--fg-muted)]">
            <summary className="cursor-pointer hover:text-[var(--fg)]">About this model</summary>
            <p className="pt-2 leading-relaxed">{eng.about}</p>
          </details>
        )}
      </div>
    )
  }

  const renderReadyCard = (eng: HubEngine) => {
    const isCloud = eng.provider_type === 'cloud'
    const job = activeJobFor(eng.name)
    const testRes = testResults[eng.name]
    const auth = eng.auth_status
    const hasWeights = (eng.weights_bytes ?? 0) > 0 || Boolean(eng.weights_path)
    const isConfirmingUninstall = !isCloud && confirmUninstall === eng.name
    return (
      <div
        key={eng.name}
        id={`hub-card-${eng.name}`}
        className={cn(
          'rounded-xl bg-[var(--bg-elevated)] p-5 space-y-4 border',
          eng.running ? 'border-[var(--local)]/45' : 'border-transparent',
        )}
      >
        {titleRow(eng)}
        <div className="flex justify-between items-center flex-wrap gap-2">
          <VoicePreview engine={eng} jobs={jobs} />
          {detailsButton(eng)}
        </div>
        {expanded[eng.name] && modelInfo(eng)}

        {expanded[eng.name] && isCloud && auth?.configured && (
          <div className="flex items-center gap-1.5 text-[11px] text-[var(--fg-muted)]">
            <CheckCircle2 className="w-3 h-3 text-[var(--local)]" />
            <span className="font-mono">{auth.masked}</span>
            <span className="text-[var(--fg-faint)]">
              · {auth.source === 'file' ? 'Local file' : auth.source === 'keychain' ? 'Keychain' : auth.source}
            </span>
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
        {keptNote(eng)}

        {isConfirmingUninstall ? (
          uninstallConfirm(eng)
        ) : expanded[eng.name] && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {isCloud ? (
              <>
                <Button size="xs" variant="ghost" disabled={testingName === eng.name} onClick={() => void handleTestProvider(eng)}>
                  <ShieldCheck className="w-3 h-3" /> {testingName === eng.name ? 'Testing…' : 'Test'}
                </Button>
                {auth?.source?.startsWith('env:') ? (
                  <span className="text-[11px] text-[var(--fg-muted)]">
                    Update {auth.source.slice(4)} and restart Studio to change this key.
                  </span>
                ) : (
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setKeyFormOpen((p) => ({ ...p, [eng.name]: !p[eng.name] }))}
                  >
                    <KeyRound className="w-3 h-3" /> Replace key
                  </Button>
                )}
                {auth?.configured && !auth.source?.startsWith('env:') && (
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
                    title="Update adapter and packages for this engine"
                    onClick={() => void act(() => api.updateEngine(eng.name))}
                  >
                    <RefreshCw className="w-3 h-3" /> Update
                  </Button>
                )}
                {!eng.builtin && (hasWeights || eng.venv_dir) && (
                  <Button
                    size="xs"
                    variant="ghost"
                    className="ml-auto"
                    disabled={Boolean(job) || deleting === eng.name}
                    title="Uninstall engine environment and weights"
                    onClick={() => {
                      setIncludeSharedHf(false)
                      setConfirmUninstall(eng.name)
                    }}
                  >
                    <Trash2 className="w-3 h-3 text-[var(--danger)]" /> Uninstall
                  </Button>
                )}
              </>
            )}
          </div>
        )}
      </div>
    )
  }

  const renderOneClickCard = (eng: HubEngine) => {
    const isCloud = eng.provider_type === 'cloud'
    const setupState = setup.stateFor(eng.name)
    const otherJob = setupState ? undefined : activeJobFor(eng.name) // e.g. an install started from the CLI
    const isConfirming = confirming === eng.name
    const weights = missingWeightsText(eng)
    const needsInstall = !eng.installed
    const sizeText = setupSizeText(eng) || 'unknown size'
    const starting = setup.isStarting(eng.name)
    const cancelled = setup.outcomeFor(eng.name) === 'cancelled'

    return (
      <div
        key={eng.name}
        id={`hub-card-${eng.name}`}
        className="rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)] p-5 space-y-4 flex flex-col"
      >
        {titleRow(eng, !isCloud && eng.installed ? <Badge tone="warn">Weights missing</Badge> : undefined)}
        {isCloud ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <Button variant="secondary" aria-expanded={!!keyFormOpen[eng.name]} onClick={() => setKeyFormOpen(prev => ({ ...prev, [eng.name]: !prev[eng.name] }))}>
                <KeyRound size={14} /> {keyFormOpen[eng.name] ? 'Cancel' : 'Connect key'}
              </Button>
              {detailsButton(eng)}
            </div>
            {keyFormOpen[eng.name] && (
              <ProviderKeyForm
                engine={eng}
                onSaved={() => {
                  setKeyFormOpen((p) => ({ ...p, [eng.name]: false }))
                  onRefresh()
                  void handleTestProvider(eng)
                }}
                onError={onError}
              />
            )}
          </div>
        ) : setupState ? (
          <SetupProgress state={setupState} onCancel={() => void setup.cancel(eng.name)} />
        ) : otherJob ? (
          jobProgress(otherJob)
        ) : isConfirming ? (
          <div className="rounded-lg bg-[var(--bg-subtle)] p-3 space-y-2 text-xs">
            <div className="text-[var(--fg)] font-medium">
              {needsInstall ? `Download & install ${eng.title}?` : `Download ${eng.title} weights?`}
            </div>
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[11px]">
              <dt className="text-[var(--fg-faint)]">Size</dt>
              <dd className="font-mono tabular-nums text-[var(--fg)]">
                {sizeText}
                {needsInstall && weights && eng.specs?.disk_size && (
                  <span className="text-[var(--fg-faint)]"> (weights {weights})</span>
                )}
              </dd>
              <dt className="text-[var(--fg-faint)]">License</dt>
              <dd className="text-[var(--fg)]">{eng.license || '—'}</dd>
              <dt className="text-[var(--fg-faint)]">Weights</dt>
              <dd className="font-mono text-[var(--fg-muted)] truncate" title={eng.download_dir || undefined}>
                {setupDestination(eng)}
              </dd>
              {needsInstall && (
                <>
                  <dt className="text-[var(--fg-faint)]">Environment</dt>
                  <dd className="font-mono text-[var(--fg-muted)] truncate">~/.tts-takes/engines/{eng.name}</dd>
                </>
              )}
            </dl>
            <div className="text-[11px] text-[var(--fg-faint)]">
              {needsInstall
                ? 'An isolated Python environment (via uv), then the weights, in one step. Never touches your project folders; you can cancel any time.'
                : 'One shared copy for all projects; you can cancel any time.'}
            </div>
            <div className="flex items-center gap-1.5 pt-0.5">
              <Button
                size="xs"
                variant="primary"
                disabled={starting}
                onClick={() => {
                  setConfirming(null)
                  void setup.start(eng)
                }}
              >
                <Download className="w-3 h-3" /> Confirm download
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setConfirming(null)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div className="mt-auto pt-0.5 space-y-1.5">
            {cancelled && <div className="text-[11px] text-[var(--fg-faint)]">Download cancelled. Start again any time.</div>}
            <div className="flex items-center justify-between flex-wrap gap-2 min-w-0">
              <Button
                size="sm"
                variant="secondary"
                disabled={starting}
                onClick={() => {
                  setup.clearOutcome(eng.name)
                  setConfirming(eng.name)
                }}
              >
                <Download className="w-3 h-3" />
                {starting ? 'Starting…' : needsInstall ? 'Install' : 'Download weights'}
              </Button>
              {detailsButton(eng)}
            </div>
          </div>
        )}
        {expanded[eng.name] && modelInfo(eng)}
        {keptNote(eng)}
      </div>
    )
  }

  const statusCell = (e: HubEngine) => {
    if (!e.runnable) {
      if (e.availability === 'apple_silicon_only') {
        return <span className="text-[11px] text-[var(--fg-muted)]">Apple Silicon only</span>
      }
      return <span className="text-[11px] text-[var(--fg-faint)]">{e.availability === 'connector_roadmap' ? 'Planned' : 'Preview'}</span>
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
        <Button size="xs" variant="primary" onClick={() => focusProvider(e.name)}>
          Connect Key
        </Button>
      )
    }
    const running = setup.stateFor(e.name)
    if (running) {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] font-mono tabular-nums text-[var(--accent)]" title={running.job.message}>
          <Download className="w-3 h-3" />
          {running.job.progress != null ? `${Math.round(running.job.progress)}%` : '…'}
        </span>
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
        <Download className="w-3 h-3" /> {e.installed ? 'Download weights' : 'Download & Install'}
      </Button>
    )
  }

  /** Real bytes on disk once something is downloaded, else the catalog estimate. */
  const diskCell = (e: HubEngine) => {
    const onDisk = (e.weights_bytes ?? 0) + (e.venv_bytes ?? 0)
    const ram = e.specs?.ram_min_gb ? ` · ${e.specs.ram_min_gb} GB RAM` : ''
    if (onDisk > 0) {
      return (
        <span title={`On disk: ${diskFootprint(e.weights_bytes, e.venv_bytes)}`}>
          <span className="text-[var(--fg)]">{formatBytes(onDisk)}</span> on disk{ram}
        </span>
      )
    }
    return `${e.specs?.disk_size || '—'}${ram}`
  }

  const compareTable = (rows: HubEngine[]) => (
    <div className="overflow-x-auto rounded-xl bg-[var(--bg-elevated)]">
      <table className="w-full text-left text-xs border-collapse">
        <thead>
          <tr className="text-[11px] text-[var(--fg-faint)] border-b border-[var(--border)]">
            <th className="py-2 px-3 font-medium">Name</th>
            <th className="py-2 px-3 font-medium">Provider</th>
            <th className="py-2 px-3 font-medium">Params</th>
            <th className="py-2 px-3 font-medium">Disk</th>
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
                    <a href={modelHomepage(e.specs.homepage)} target="_blank" rel="noreferrer" className="text-[var(--fg-faint)] hover:text-[var(--fg)]">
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
              <td className="py-2 px-3 font-mono text-[11px] tabular-nums text-[var(--fg-muted)] whitespace-nowrap">{diskCell(e)}</td>
              <td className="py-2 px-3 font-mono text-[11px] text-[var(--fg-muted)] max-w-[200px]" title={languageList(e).join(', ')}>
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="truncate">
                    {languageSummary(e) || '—'}
                  </span>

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
            { id: 'cloud' as const, label: 'Cloud & API keys' },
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
              {sectionHeader('Available', oneClick.length)}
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
            <section>
              <details open={Boolean(search.trim())}>
                <summary className="cursor-pointer text-sm text-[var(--fg-muted)]">Discovery catalog · {catalog.length}</summary>
                <div className="mt-3">{compareTable(catalog)}</div>
              </details>
            </section>
          )}

          {filtered.length === 0 && <div className="text-xs text-[var(--fg-muted)] py-8 text-center">No models match.</div>}
        </>
      )}
    </div>
  )
}
