/**
 * One-click local engine setup: install the engine env, then (if weights are
 * still missing) download its model files. Progress is followed through the
 * SSE-fed `jobs` list owned by App. Shared by the Model Hub and onboarding.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import type { HubEngine, Job } from '@/types'

export type SetupPhase = 'install' | 'download'

interface Pending {
  phase: SetupPhase
  job: Job
}

export interface EngineSetupState {
  phase: SetupPhase
  /** Live job (from SSE) or the job returned by the POST until SSE catches up. */
  job: Job
  /** 1 or 2; total steps is 2 when an install is followed by a weights download. */
  step: number
  steps: number
}

/** Engines that can synthesize right now. */
export function isEngineReady(e: HubEngine): boolean {
  if (!e.runnable) return false
  if (e.provider_type === 'cloud') return e.availability === 'ready' || Boolean(e.auth_status?.configured)
  return e.installed && e.models_ready
}

/** Human size of the weights still missing, e.g. "325 MB + 28 MB". */
export function missingWeightsText(e: HubEngine): string {
  const sizes = e.missing_models.map((m) => m.size).filter(Boolean) as string[]
  return sizes.join(' + ')
}

export function useEngineSetup(jobs: Job[], onRefresh: () => void, onError: (msg: string) => void) {
  const [pending, setPending] = useState<Record<string, Pending>>({})
  const [twoStep, setTwoStep] = useState<Record<string, boolean>>({})
  const handled = useRef<Set<string>>(new Set())
  const onRefreshRef = useRef(onRefresh)
  onRefreshRef.current = onRefresh
  const onErrorRef = useRef(onError)
  onErrorRef.current = onError

  const clear = (name: string) =>
    setPending((p) => {
      const next = { ...p }
      delete next[name]
      return next
    })

  const startDownload = useCallback(async (name: string) => {
    const job = await api.downloadModels(name)
    setPending((p) => ({ ...p, [name]: { phase: 'download', job } }))
  }, [])

  /** Install (if needed) then download weights (if needed). */
  const start = useCallback(
    async (eng: HubEngine) => {
      try {
        if (!eng.installed) {
          const job = await api.installEngine(eng.name)
          setTwoStep((p) => ({ ...p, [eng.name]: true }))
          setPending((p) => ({ ...p, [eng.name]: { phase: 'install', job } }))
        } else if (!eng.models_ready) {
          setTwoStep((p) => ({ ...p, [eng.name]: false }))
          await startDownload(eng.name)
        }
      } catch (e) {
        onErrorRef.current((e as Error).message)
      }
    },
    [startDownload],
  )

  useEffect(() => {
    for (const [name, p] of Object.entries(pending)) {
      const live = jobs.find((j) => j.id === p.job.id)
      const status = live?.status ?? p.job.status
      if (status !== 'done' && status !== 'failed') continue
      if (handled.current.has(p.job.id)) continue
      handled.current.add(p.job.id)
      if (status === 'failed') {
        // App already toasts job failures from SSE
        clear(name)
        onRefreshRef.current()
        continue
      }
      if (p.phase === 'install') {
        void (async () => {
          try {
            const r = await api.hubEngines()
            const fresh = r.engines.find((e) => e.name === name)
            if (fresh && fresh.installed && !fresh.models_ready) {
              await startDownload(name)
            } else {
              clear(name)
            }
          } catch (e) {
            clear(name)
            onErrorRef.current((e as Error).message)
          }
          onRefreshRef.current()
        })()
      } else {
        clear(name)
        onRefreshRef.current()
      }
    }
  }, [jobs, pending, startDownload])

  const stateFor = useCallback(
    (name: string): EngineSetupState | null => {
      const p = pending[name]
      if (!p) return null
      const live = jobs.find((j) => j.id === p.job.id) ?? p.job
      const steps = twoStep[name] ? 2 : 1
      return { phase: p.phase, job: live, step: p.phase === 'install' ? 1 : steps, steps }
    },
    [pending, jobs, twoStep],
  )

  return { start, stateFor }
}
