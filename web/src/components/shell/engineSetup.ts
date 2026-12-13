/**
 * One-click local engine setup: a single cancellable `engine_setup` job creates the isolated environment (if
 * missing, 0–40%) and downloads the missing weights (40–100%). Progress is followed through the SSE-fed `jobs`
 * list owned by App. Shared by the Model Hub and onboarding.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { jobFinished, latestSetupJob, setupPhase, setupStepLabel, type SetupPhase } from '@/lib/engineState'
import type { HubEngine, Job } from '@/types'

export { isEngineReady, missingWeightsText } from '@/lib/engineState'
export type { SetupPhase }

interface Pending {
  job: Job
  /** 2 when the environment is created first, 1 for a weights-only setup. */
  steps: number
}

export interface EngineSetupState {
  phase: SetupPhase
  /** Live job (from SSE) or the job returned by the POST until SSE catches up. */
  job: Job
  /** 1 or 2 of `steps`. */
  step: number
  steps: number
  /** "Step 1/2 · Creating environment" */
  label: string
  cancellable: boolean
  cancelling: boolean
}

/** "412 MB" / "3.1 GB" for a memory size given in MB. */
export function formatMemory(mb: number): string {
  return mb >= 1000 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`
}

const omit = <T,>(rec: Record<string, T>, key: string): Record<string, T> => {
  if (!(key in rec)) return rec
  const next = { ...rec }
  delete next[key]
  return next
}

export function useEngineSetup(jobs: Job[], onRefresh: () => void, onError: (msg: string) => void) {
  const [pending, setPending] = useState<Record<string, Pending>>({})
  const [starting, setStarting] = useState<Record<string, boolean>>({})
  const [cancelling, setCancelling] = useState<Record<string, boolean>>({}) // by job id
  const [outcomes, setOutcomes] = useState<Record<string, 'failed' | 'cancelled'>>({})
  const handled = useRef<Set<string>>(new Set())
  const onRefreshRef = useRef(onRefresh)
  onRefreshRef.current = onRefresh
  const onErrorRef = useRef(onError)
  onErrorRef.current = onError

  /** Create the environment if needed, then download the missing weights: one job. */
  const start = useCallback(async (eng: Pick<HubEngine, 'name' | 'installed'>) => {
    setStarting((p) => ({ ...p, [eng.name]: true }))
    setOutcomes((p) => omit(p, eng.name))
    try {
      const job = await api.setupEngine(eng.name)
      setPending((p) => ({ ...p, [eng.name]: { job, steps: eng.installed ? 1 : 2 } }))
    } catch (e) {
      onErrorRef.current((e as Error).message)
    } finally {
      setStarting((p) => omit(p, eng.name))
    }
  }, [])

  // Finished (done / failed / cancelled): forget the job and reload the hub. App toasts the outcome from SSE.
  useEffect(() => {
    for (const [name, p] of Object.entries(pending)) {
      const live = jobs.find((j) => j.id === p.job.id) ?? p.job
      if (!jobFinished(live.status) || handled.current.has(live.id)) continue
      handled.current.add(live.id)
      setPending((prev) => omit(prev, name))
      setCancelling((prev) => omit(prev, live.id))
      if (live.status !== 'done') setOutcomes((prev) => ({ ...prev, [name]: live.status as 'failed' | 'cancelled' }))
      onRefreshRef.current()
    }
  }, [jobs, pending])

  const stateFor = useCallback(
    (name: string): EngineSetupState | null => {
      const p = pending[name]
      const own = p ? (jobs.find((j) => j.id === p.job.id) ?? p.job) : null
      // Fall back to a setup started elsewhere (onboarding, another tab) or before a page reload
      const job = own && !jobFinished(own.status) ? own : latestSetupJob(jobs, name)
      if (!job) return null
      const steps = p && job.id === p.job.id ? p.steps : 2
      const phase = steps < 2 ? 'download' : setupPhase(job.progress)
      return {
        phase,
        job,
        step: phase === 'install' || steps < 2 ? 1 : 2,
        steps,
        label: setupStepLabel(phase, steps),
        cancellable: job.cancellable !== false,
        cancelling: Boolean(cancelling[job.id]),
      }
    },
    [pending, jobs, cancelling],
  )
  const stateForRef = useRef(stateFor)
  stateForRef.current = stateFor

  /** Ask the server to stop the engine's running setup job. */
  const cancel = useCallback(async (name: string) => {
    const s = stateForRef.current(name)
    if (!s || s.cancelling) return
    const id = s.job.id
    setCancelling((p) => ({ ...p, [id]: true }))
    try {
      const r = await api.cancelJob(id)
      // The answer can beat SSE; keep our copy current so a finished job is noticed either way
      setPending((p) => {
        const hit = Object.entries(p).find(([, v]) => v.job.id === id)
        return hit ? { ...p, [hit[0]]: { ...hit[1], job: r.job } } : p
      })
    } catch (e) {
      setCancelling((p) => omit(p, id))
      onErrorRef.current((e as Error).message)
    }
  }, [])

  const isStarting = useCallback((name: string) => Boolean(starting[name]), [starting])
  /** How this view's last setup of `name` ended, when it did not succeed. */
  const outcomeFor = useCallback((name: string) => outcomes[name] ?? null, [outcomes])
  const clearOutcome = useCallback((name: string) => setOutcomes((p) => omit(p, name)), [])

  return { start, cancel, stateFor, isStarting, outcomeFor, clearOutcome }
}
