/**
 * Pure helpers for local engine setup and model storage (Model Hub, onboarding, settings).
 * No `@/` aliases and no JSX, so `node --test` can import it directly.
 */
import type { DeleteWeightsResult, HubEngine, Job } from '../types'
import { formatBytes, shortenHome } from './bytes.ts'

export type SetupPhase = 'install' | 'download'

/** An `engine_setup` job spends 0–40% creating the environment and 40–100% downloading weights. */
export const SETUP_INSTALL_SHARE = 40

export const jobActive = (status: Job['status']) => status === 'queued' || status === 'running'
export const jobFinished = (status: Job['status']) => status === 'done' || status === 'failed' || status === 'cancelled'

export function setupPhase(progress: number | null | undefined): SetupPhase {
  return progress == null || progress < SETUP_INSTALL_SHARE ? 'install' : 'download'
}

/** "Step 1/2 · Creating environment"; a weights-only setup (steps = 1) is just "Downloading weights". */
export function setupStepLabel(phase: SetupPhase, steps = 2): string {
  if (steps < 2) return 'Downloading weights'
  return phase === 'install' ? 'Step 1/2 · Creating environment' : 'Step 2/2 · Downloading weights'
}

/** Engines that can synthesize right now. */
export function isEngineReady(e: HubEngine): boolean {
  if (!e.runnable) return false
  if (e.provider_type === 'cloud') return e.availability === 'ready' || Boolean(e.auth_status?.configured)
  return e.installed && e.models_ready
}

// Quick Lab starts locally. Cloud use requires both consent and selection for this prompt.
export function quickLabEngines(engines: HubEngine[], choices: Record<string, boolean>): HubEngine[] {
  return engines.filter(e => {
    if (!isEngineReady(e)) return false
    if (e.provider_type === 'cloud') return Boolean(e.auth_status?.consent && choices[e.name] === true)
    return choices[e.name] ?? true
  })
}

/** A runnable local engine that still needs Download & Install (environment and/or weights). */
export function setupNeeded(e: Pick<HubEngine, 'runnable' | 'provider_type' | 'installed' | 'models_ready'>): boolean {
  return e.runnable && e.provider_type === 'local' && !(e.installed && e.models_ready)
}

/** Human size of the weights still missing, e.g. "325 MB + 28 MB". */
export function missingWeightsText(e: Pick<HubEngine, 'missing_models'>): string {
  const sizes = e.missing_models.map((m) => m.size).filter(Boolean) as string[]
  return sizes.join(' + ')
}

/** What Download & Install will fetch: the full size before an install, the missing weights after. */
export function setupSizeText(e: HubEngine): string {
  const weights = missingWeightsText(e)
  return e.installed ? weights || e.specs?.disk_size || '' : e.specs?.disk_size || weights
}

/** Where Download & Install puts the weights, shortened ("~/.tts-takes/models/piper"). */
export function setupDestination(e: Pick<HubEngine, 'name' | 'download_dir'>): string {
  return shortenHome(e.download_dir) || `~/.tts-takes/models/${e.name}`
}

/** Newest queued/running `engine_setup` job of an engine, to re-attach after a reload or a view switch. */
export function latestSetupJob(jobs: Job[], engine: string): Job | null {
  let best: Job | null = null
  for (const j of jobs) {
    if (j.kind !== 'engine_setup' || j.meta?.engine !== engine || !jobActive(j.status)) continue
    if (!best || j.created > best.created) best = j // ties keep the earlier entry (the SSE list is newest-first)
  }
  return best
}

/** Short chip text for a weights location. */
export function locationLabel(location: string | null | undefined): string {
  switch (location) {
    case 'central':
      return 'Models folder'
    case 'legacy_cache':
      return 'Legacy cache'
    case 'hf_cache':
      return 'HF cache'
    case 'custom':
      return 'Custom'
    default:
      return 'None'
  }
}

/** Where the weights live when it is not the models folder ("in legacy cache ~/.cache/tts-takes/kokoro"), else ''. */
export function weightsLocationNote(location: string | null | undefined, path?: string | null): string {
  switch (location) {
    case 'legacy_cache':
      return `in legacy cache ${shortenHome(path) || '~/.cache/tts-takes'}`
    case 'hf_cache':
      return 'in shared Hugging Face cache'
    case 'custom':
      return path ? `in ${shortenHome(path)}` : 'in a custom folder'
    default:
      return ''
  }
}

/** Weights that only live in the shared HF cache are kept by a plain delete; the confirmation says so and opts in. */
export const deleteNeedsSharedCache = (location: string | null | undefined) => location === 'hf_cache'

/** "~/.cache/huggingface/hub/models--x (shared with other apps)", one per kept folder. */
export function keptSummary(kept: DeleteWeightsResult['kept'] | null | undefined): string {
  return (kept ?? []).map((k) => `${shortenHome(k.path)} (${k.reason})`).join(', ')
}

/** Toast after deleting weights or uninstalling: "Kokoro weights deleted · freed 353 MB · kept …". */
export function deletionSummary(
  title: string,
  result: DeleteWeightsResult | null | undefined,
  opts: { uninstalled?: boolean; extraFreedBytes?: number } = {},
): string {
  const freed = (result?.freed_bytes ?? 0) + (opts.extraFreedBytes ?? 0)
  const bits = [opts.uninstalled ? `${title} uninstalled` : `${title} weights deleted`]
  if (freed >= 1) bits.push(`freed ${formatBytes(freed)}`)
  if (result?.kept?.length) bits.push(`kept ${keptSummary(result.kept)}`)
  return bits.join(' · ')
}
