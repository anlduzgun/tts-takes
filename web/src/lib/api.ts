import type {
  AgentConfig,
  AgentCritique,
  BrowseResult,
  CritiqueStatus,
  CritiqueTarget,
  DeleteWeightsResult,
  HubEngine,
  HubStorage,
  Job,
  Notebook,
  NotebookCell,
  NotebookOutput,
  NotebookSummary,
  Preferences,
  Preset,
  ProjectState,
  ProjectSummary,
  ProviderAuthStatus,
  RemoveEngineResult,
  ScratchRunResult,
  ReviewSource,
  RegionNote,
} from '@/types'

let lastMutation = 0
let mutationsInFlight = 0

/**
 * When this tab last changed something on the server (any non-GET request — "now" while one is still running — or a
 * job event for this tab's project): file-watcher events that follow are our own echo, not an outside edit worth a toast.
 */
export function lastLocalMutationAt(): number {
  return mutationsInFlight > 0 ? Date.now() : lastMutation
}

/** Note local activity that is not a request from `api` (e.g. a job SSE event while our job runs). */
export function markLocalMutation() {
  lastMutation = Date.now()
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const mutating = Boolean(init?.method && init.method.toUpperCase() !== 'GET')
  const headers: Record<string, string> = {}
  if (init?.body && !(init.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
  }
  if (mutating) {
    markLocalMutation()
    mutationsInFlight++
  }
  let r: Response
  try {
    r = await fetch(url, {
      ...init,
      headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) },
    })
  } finally {
    if (mutating) {
      mutationsInFlight--
      markLocalMutation() // the server wrote while handling it: count from its answer too
    }
  }
  const text = await r.text()
  let data: unknown = {}
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { detail: text }
  }
  if (!r.ok) {
    const errObj = data as { detail?: string; error?: string }
    throw new Error(errObj.detail || errObj.error || `Request failed (${r.status})`)
  }
  return data as T
}

export const api = {
  // Projects
  listProjects: () => req<{ tts_takes: boolean; projects: ProjectSummary[]; list: string }>('/api/projects'),
  createProject: (body: {
    folder: string
    title: string
    template: 'lab' | 'script' | 'import'
    takes: Array<Record<string, unknown>>
    script_text?: string
    export_dir?: string
    vault_note?: string
    target_lufs?: number
  }) => req<{ id: string; config: string }>('/api/projects/create', { method: 'POST', body: JSON.stringify(body) }),
  openProject: (path: string) =>
    req<{ id: string; config: string }>('/api/projects/open', { method: 'POST', body: JSON.stringify({ path }) }),
  removeProject: (pid: string) => req<{ ok: boolean }>(`/api/projects/${pid}`, { method: 'DELETE' }),
  getProject: (pid: string) => req<ProjectState>(`/api/projects/${pid}`),
  updateProjectSettings: (pid: string, patch: Record<string, unknown>) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/settings`, { method: 'PATCH', body: JSON.stringify(patch) }),

  // Cast profiles (zero-TOML [[takes]])
  upsertCast: (pid: string, entry: Record<string, unknown>, oldName?: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/cast`, {
      method: 'POST',
      body: JSON.stringify({ entry, old_name: oldName ?? null }),
    }),
  deleteCast: (pid: string, name: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/cast/${encodeURIComponent(name)}`, { method: 'DELETE' }),

  // Script Studio
  scriptOp: (pid: string, body: Record<string, unknown>) =>
    req<{ ok: boolean; line: string }>(`/api/projects/${pid}/script`, { method: 'POST', body: JSON.stringify(body) }),
  importScript: (pid: string, text: string, replace = false) =>
    req<{ ok: boolean; added: number }>(`/api/projects/${pid}/script/import`, {
      method: 'POST',
      body: JSON.stringify({ text, replace }),
    }),
  pick: (pid: string, line: string, variant: string | null) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/pick`, { method: 'POST', body: JSON.stringify({ line, variant }) }),
  changeRegion: ({ projectId, target }: ReviewSource, change: Omit<RegionNote, 'id'> & { id?: string } | { id: string; delete: true }) =>
    req<{ regions: RegionNote[] }>(`/api/projects/${projectId}/region-note`, {
      method: 'POST',
      body: JSON.stringify({ target, ...change }),
    }),
  /** Apply / dismiss / reopen an agent's critique on a notebook output or a script take. */
  updateCritiqueStatus: (pid: string, target: CritiqueTarget, id: string, status: CritiqueStatus) =>
    req<{ critique: AgentCritique; critiques: AgentCritique[] }>(`/api/projects/${pid}/critiques/status`, {
      method: 'POST',
      body: JSON.stringify({ target, id, status }),
    }),
  note: (pid: string, line: string, variant: string, note: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/note`, { method: 'POST', body: JSON.stringify({ line, variant, note }) }),
  hide: (pid: string, line: string, variant: string, hidden: boolean) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/hide`, { method: 'POST', body: JSON.stringify({ line, variant, hidden }) }),
  generate: (pid: string, body: { lines?: string[]; takes?: string[]; force?: boolean } = {}) =>
    req<Job>(`/api/projects/${pid}/generate`, { method: 'POST', body: JSON.stringify(body) }),
  variant: (pid: string, body: Record<string, unknown>) =>
    req<Job>(`/api/projects/${pid}/variant`, { method: 'POST', body: JSON.stringify(body) }),
  phonemize: (pid: string, engine: string, settings: Record<string, unknown>, text: string) =>
    req<{ phonemes: string }>(`/api/projects/${pid}/phonemize`, {
      method: 'POST',
      body: JSON.stringify({ engine, settings, text }),
    }),
  exportProject: (pid: string, body: { dest?: string; apply_gain?: boolean; save_dest?: boolean }) =>
    req<{ dest: string; short_dest: string; count: number; missing: string[]; old_text: string }>(
      `/api/projects/${pid}/export`,
      { method: 'POST', body: JSON.stringify(body) },
    ),

  // Reference clips
  uploadRef: (pid: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<{ ok: boolean; name: string; rel: string; url: string }>(`/api/projects/${pid}/refs/upload`, {
      method: 'POST',
      body: fd,
    })
  },
  deleteRef: (pid: string, filename: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/refs/${encodeURIComponent(filename)}`, { method: 'DELETE' }),

  // Notebooks
  listNotebooks: (pid: string) => req<{ notebooks: NotebookSummary[] }>(`/api/projects/${pid}/notebooks`),
  createNotebook: (pid: string, title: string) =>
    req<{ notebook: Notebook }>(`/api/projects/${pid}/notebooks`, { method: 'POST', body: JSON.stringify({ title }) }),
  getNotebook: (pid: string, nid: string) => req<{ notebook: Notebook }>(`/api/projects/${pid}/notebooks/${nid}`),
  renameNotebook: (pid: string, nid: string, title: string) =>
    req<{ notebook: Notebook }>(`/api/projects/${pid}/notebooks/${nid}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),
  deleteNotebook: (pid: string, nid: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/notebooks/${nid}`, { method: 'DELETE' }),
  /** Restore a notebook soft-deleted into notebooks/.trash/ (Undo). */
  restoreNotebook: (pid: string, nid: string) =>
    req<{ notebook: Notebook }>(`/api/projects/${pid}/notebooks/${nid}/restore`, { method: 'POST' }),
  /** Re-insert a full deleted cell (id, outputs and all) at `index` (Undo). */
  restoreCell: (pid: string, nid: string, cell: NotebookCell, index: number) =>
    req<{ cell: NotebookCell }>(`/api/projects/${pid}/notebooks/${nid}/cells/restore`, {
      method: 'POST',
      body: JSON.stringify({ cell, index }),
    }),
  addCell: (pid: string, nid: string, kind: NotebookCell['kind'], afterId?: string, data?: Record<string, unknown>) =>
    req<{ cell: NotebookCell }>(`/api/projects/${pid}/notebooks/${nid}/cells`, {
      method: 'POST',
      body: JSON.stringify({ kind, after_id: afterId ?? null, data: data ?? null }),
    }),
  updateCell: (pid: string, nid: string, cid: string, patch: Record<string, unknown>) =>
    req<{ cell: NotebookCell }>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteCell: (pid: string, nid: string, cid: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}`, { method: 'DELETE' }),
  moveCell: (pid: string, nid: string, cid: string, direction: -1 | 1) =>
    req<{ notebook: Notebook }>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}/move`, {
      method: 'POST',
      body: JSON.stringify({ direction }),
    }),
  runCell: (pid: string, nid: string, cid: string, targetIds?: string[]) =>
    req<Job>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}/run`, {
      method: 'POST',
      body: JSON.stringify({ target_ids: targetIds ?? null }),
    }),
  /** Body: engine?, settings?, text?, seed?, label?, note?, origin? (one-line rationale shown on the new take). */
  forkOutput: (
    pid: string,
    nid: string,
    cid: string,
    oid: string,
    body: Record<string, unknown> & { origin?: string | null },
  ) =>
    req<Job>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}/outputs/${oid}/fork`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  patchOutput: (pid: string, nid: string, cid: string, oid: string, body: { starred?: boolean; hidden?: boolean; note?: string }) =>
    req<{ output: NotebookOutput }>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}/outputs/${oid}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  promoteCell: (pid: string, nid: string, cid: string, outputId?: string, lineId?: string) =>
    req<{ ok: boolean; line: string; take: string | null }>(`/api/projects/${pid}/notebooks/${nid}/cells/${cid}/promote`, {
      method: 'POST',
      body: JSON.stringify({ output_id: outputId ?? null, line_id: lineId ?? null }),
    }),

  // Model Hub & Providers
  hubEngines: (projectId?: string) =>
    req<{ engines: HubEngine[]; home: string; models_root?: string }>(
      projectId ? `/api/hub/engines?project_id=${encodeURIComponent(projectId)}` : '/api/hub/engines',
    ),
  /** One cancellable job: isolated environment (if missing, 0–40%) then the missing weights (40–100%). */
  setupEngine: (name: string) =>
    req<Job>(`/api/hub/engines/${encodeURIComponent(name)}/setup`, { method: 'POST', body: JSON.stringify({ confirm: true }) }),
  deleteEngineWeights: (name: string, includeLegacyHf = false) =>
    req<DeleteWeightsResult>(
      `/api/hub/engines/${encodeURIComponent(name)}/weights?include_legacy_hf=${includeLegacyHf}`,
      { method: 'DELETE' },
    ),
  hubStorage: () => req<HubStorage>('/api/hub/storage'),
  installEngine: (name: string) =>
    req<Job>(`/api/hub/engines/${encodeURIComponent(name)}/install`, { method: 'POST', body: JSON.stringify({ confirm: true }) }),
  downloadModels: (name: string) =>
    req<Job>(`/api/hub/engines/${encodeURIComponent(name)}/download`, { method: 'POST', body: JSON.stringify({ confirm: true }) }),
  updateEngine: (name: string) => req<Job>(`/api/hub/engines/${encodeURIComponent(name)}/update`, { method: 'POST' }),
  stopEngine: (name: string) => req<{ ok: boolean; stopped: number }>(`/api/hub/engines/${encodeURIComponent(name)}/stop`, { method: 'POST' }),
  /** Remove the engine's environment; with includeWeights its downloaded weights too (and optionally shared HF cache). */
  removeEngine: (name: string, includeWeights = false, includeLegacyHf = false) => {
    const params = new URLSearchParams()
    if (includeWeights) params.set('include_weights', 'true')
    if (includeLegacyHf) params.set('include_legacy_hf', 'true')
    const qs = params.toString()
    return req<RemoveEngineResult>(`/api/hub/engines/${encodeURIComponent(name)}${qs ? `?${qs}` : ''}`, {
      method: 'DELETE',
    })
  },
  audition: (body: { engine: string; text: string; settings: Record<string, unknown>; seed?: number | null }) =>
    req<Job>('/api/hub/audition', { method: 'POST', body: JSON.stringify(body) }),
  saveProviderSecret: (name: string, apiKey: string, consent = true) =>
    req<{ ok: boolean; storage: string; status: ProviderAuthStatus }>(`/api/hub/providers/${encodeURIComponent(name)}/secret`, {
      method: 'POST',
      body: JSON.stringify({ api_key: apiKey, consent }),
    }),
  deleteProviderSecret: (name: string) =>
    req<{ ok: boolean; status: ProviderAuthStatus }>(`/api/hub/providers/${encodeURIComponent(name)}/secret`, { method: 'DELETE' }),
  setProviderConsent: (name: string, consent: boolean) =>
    req<{ ok: boolean; consent: boolean }>(`/api/hub/providers/${encodeURIComponent(name)}/consent`, {
      method: 'POST',
      body: JSON.stringify({ consent }),
    }),
  testProvider: (name: string, apiKey?: string) =>
    req<{ ok: boolean; models: string[]; error?: string; total_models?: number }>(
      `/api/hub/providers/${encodeURIComponent(name)}/test`,
      { method: 'POST', body: JSON.stringify({ api_key: apiKey || null }) },
    ),

  // Agents (MCP): connection snippets for Claude Code, Codex CLI, Antigravity, Cursor, any MCP client
  agentConfig: () => req<AgentConfig>('/api/agents/config'),

  // Quick Lab: one line across every ready engine, in the ~/.tts-takes/scratch project
  scratchRun: (text: string, engines?: string[]) =>
    req<ScratchRunResult>('/api/scratch/run', { method: 'POST', body: JSON.stringify({ text, engines: engines ?? null }) }),

  // Presets, Preferences, Jobs, Doctor, FS
  listPresets: () => req<{ presets: Preset[] }>('/api/presets'),
  savePreset: (body: Partial<Preset> & { name: string; engine: string }) =>
    req<{ preset: Preset }>('/api/presets', { method: 'POST', body: JSON.stringify(body) }),
  deletePreset: (id: string) => req<{ ok: boolean }>(`/api/presets/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  getPreferences: () => req<Preferences>('/api/preferences'),
  patchPreferences: (patch: Partial<Preferences>) =>
    req<Preferences>('/api/preferences', { method: 'PATCH', body: JSON.stringify(patch) }),
  listJobs: (projectId?: string) =>
    req<{ jobs: Job[] }>(projectId ? `/api/jobs?project_id=${encodeURIComponent(projectId)}` : '/api/jobs'),
  cancelJob: (jobId: string) =>
    req<{ ok: boolean; job: Job }>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),
  doctor: () => req<Record<string, unknown>>('/api/doctor'),
  browseFs: (path = '') => req<BrowseResult>(`/api/fs/browse?path=${encodeURIComponent(path)}`),
  mkdirFs: (parent: string, name: string) =>
    req<{ ok: boolean; path: string }>('/api/fs/mkdir', { method: 'POST', body: JSON.stringify({ parent, name }) }),
  revealFs: (path: string) =>
    req<{ ok: boolean }>('/api/fs/reveal', { method: 'POST', body: JSON.stringify({ path }) }),
}
