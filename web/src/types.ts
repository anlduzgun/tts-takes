export interface EngineControl {
  kind: 'range' | 'voice' | 'ref' | 'choice' | 'text'
  min?: number
  max?: number
  step?: number
  options?: Array<string | null>
  help?: string
}

export interface ProviderAuthStatus {
  provider: string
  preferred_storage?: 'file' | 'keychain'
  configured: boolean
  source: string | null
  masked: string | null
  env_vars: string[]
  consent: boolean
}

export interface HubEngine {
  name: string
  title: string
  provider_type: 'local' | 'cloud'
  availability: 'ready' | 'needs_key' | 'installed' | 'installable' | 'catalog_preview' | 'connector_roadmap' | 'apple_silicon_only'
  runnable: boolean
  installed: boolean
  builtin: boolean
  running: boolean
  running_pids: number[]
  /** Memory the engine's running processes hold right now, in MB (null: not running, or it cannot be read). */
  running_rss_mb?: number | null
  models_ready: boolean
  missing_models: Array<{ file: string; size?: string }>
  model_dir: string | null
  venv_dir: string | null
  /** Bytes on disk of the downloaded weights / the isolated environment (0 for previews and cloud engines). */
  weights_bytes?: number
  venv_bytes?: number
  /** Folder the weights were found in, and what kind of place that is. */
  weights_path?: string | null
  weights_location?: WeightsLocation
  /** Absolute folder Download & Install puts the weights in (null: nothing to download). */
  download_dir?: string | null
  about: string
  languages: string[]
  license: string
  /** Whether a local engine's process runs without internet here, and how (null for cloud and built-in engines). */
  internet?: { blocked: boolean; how: string } | null
  specs: {
    params?: string
    disk_size?: string
    turkish?: 'native' | 'experimental' | 'none'
    ram_min_gb?: number
    speed_note?: string
    cloning?: boolean
    style_prompt?: boolean
    multi_speaker?: boolean
    watermark?: string
    homepage?: string
    pricing_note?: string
    tags?: string[]
  }
  auth?: {
    env_vars?: string[]
    key_url?: string
    privacy_notice?: string
  }
  auth_status?: ProviderAuthStatus | null
  capabilities: {
    deterministic?: boolean
    seed?: boolean
    timings?: boolean
    phonemes?: boolean
    voices?: string
    reference_from?: boolean
    style_prompt?: boolean
  }
  defaults: Record<string, unknown>
  controls: Record<string, EngineControl>
  voices: string[]
  voice_meta: Record<string, string>
}

/** central: the models folder · legacy_cache: ~/.cache/tts-takes · hf_cache: the shared Hugging Face cache. */
export type WeightsLocation = 'central' | 'legacy_cache' | 'hf_cache' | 'custom' | 'none'

export interface HubStorageItem {
  name: string
  title: string
  installed: boolean
  weights_bytes: number
  venv_bytes: number
  weights_path: string | null
  weights_location: WeightsLocation
}

export interface HubStorage {
  models_root: string
  engines_root: string
  total_weights_bytes: number
  total_venv_bytes: number
  items: HubStorageItem[]
}

export interface DeleteWeightsResult {
  ok: boolean
  freed_bytes: number
  removed: string[]
  /** Folders left in place (e.g. a shared Hugging Face cache) and why. */
  kept: Array<{ path: string; reason: string }>
}

export interface RemoveEngineResult {
  ok: boolean
  venv_removed?: boolean
  weights?: DeleteWeightsResult | null
}

export interface ProjectSummary {
  id: string
  config: string
  folder: string
  title: string | null
  error?: string
  lines?: number
  picked?: number
  no_takes?: number
  changed?: number
  takes?: number
  engines?: string[]
  waiting_for_claude?: number
  notebook_count?: number
  cast_count?: number
  export_dir?: string
  busy?: { by: string; what: string[] } | null
  updated?: number | null
  updated_text?: string | null
}

export interface ScriptLine {
  id: string
  text: string
  spoken: string
  max: number | null
  marks: string[]
}

export interface RegionNote {
  id: string
  start_s: number
  end_s: number
  text: string
  /** Who wrote the note: an agent slug ('claude', 'codex', …). Missing means the human. */
  by?: string
  /** ISO local time, filled in when an author (`by`) writes a new note. */
  created?: string
  kind?: 'note' | 'critique' | string
}

/** A notebook output or a script take (`created` guards against a take re-made under the same name). */
export type CritiqueTarget = { notebook: string; cell: string; output: string } | { line: string; variant: string; created?: string }

export interface ReviewSource {
  projectId: string
  target: CritiqueTarget
}

export type CritiqueStatus = 'open' | 'applied' | 'dismissed'

/** A structured suggestion an agent left on a take. The human applies (Try fix) or dismisses it. */
export interface AgentCritique {
  id: string
  by: string
  created: string
  summary: string
  /** Both or neither: the stretch of audio the critique is about. */
  start_s?: number | null
  end_s?: number | null
  suggested_settings?: Record<string, unknown> | null
  suggested_text?: string | null
  suggested_engine?: string | null
  status: CritiqueStatus
  status_by?: string
  status_changed?: string
}

/** GET /api/agents/config: how to connect any MCP client to the tts-takes server. */
export interface AgentConfig {
  server_name: string
  command: string
  args: string[]
  env: Record<string, string>
  snippets: {
    claude_code_cli: string
    codex_cli: string
    codex_toml: string
    mcp_json: string
  }
  tools: Array<{ name: string; summary: string }>
  projects_count: number
}

export interface TakeRecord {
  regions?: RegionNote[]
  file: string
  engine?: string
  provider_type?: 'local' | 'cloud'
  take?: string
  settings?: Record<string, unknown>
  seed?: number
  text?: string
  source_text?: string
  line_text?: string
  phonemes?: string | null
  emphasis?: Record<string, number>
  /** Who made it: 'config' | 'studio' | 'page' | 'notebook' | an agent slug. */
  by?: string
  /** One-line rationale (an agent's "why", or the fork note). */
  origin?: string
  parent?: string | null
  created?: string
  critiques?: AgentCritique[]
  dur?: number
  lufs?: number
  peak_db?: number
  pauses?: Array<[number, number]>
  pitch_hz?: number | null
  pitch_range_st?: number | null
  outline?: number[]
}

export interface CastTake {
  name: string
  engine: string
  settings: Record<string, unknown>
  seed: number
  note: string
  emphasis: Record<string, number>
}

export interface RefClip {
  name: string
  rel: string
  size: number
  source: 'project' | 'kokoro'
  url: string
}

export interface NotebookSummary {
  id: string
  title: string
  cell_count: number
  output_count: number
  created?: string
  updated?: string
}

export interface SynthTarget {
  id: string
  label: string
  engine: string
  settings: Record<string, unknown>
  seed?: number
  emphasis?: Record<string, number>
  phonemes?: string | null
}

export interface NotebookOutput extends TakeRecord {
  id: string
  target_id?: string
  label: string
  starred: boolean
  hidden: boolean
  note: string
  transcript_diff?: unknown
  /** Script line id this output was promoted to (persisted by promote_to_script). */
  promoted_line?: string | null
}

export interface ScratchRunResult {
  project_id: string
  notebook_id: string
  cell_id: string
  job: Job
}

export interface CompareItem {
  id: string
  label: string
  engine: string
  provider_type?: 'local' | 'cloud'
  url: string
  dur?: number
  lufs?: number
  peak_db?: number
  pitch_hz?: number | null
  outline?: number[]
  cell_id?: string
  output_id?: string
}

export interface NotebookCell {
  id: string
  kind: 'markdown' | 'synth' | 'compare' | 'agent_review' | 'audio_slice'
  title: string
  markdown?: string
  text?: string
  max?: number | null
  targets?: SynthTarget[]
  outputs?: NotebookOutput[]
  blind?: boolean
  items?: CompareItem[]
  votes?: Record<string, number>
  /** Set only when an agent added the cell. */
  by?: string
}

export interface Notebook {
  schema: number
  id: string
  title: string
  created: string
  updated: string
  cells: NotebookCell[]
}

export interface StudioMessage {
  id: number
  from: string
  text: string
  line?: string | null
  variant?: string | null
  takes?: string[]
  answers?: number[]
  time: string
  done: boolean
}

export interface ExportFile {
  name: string
  size: number
  path: string
}

export interface Job {
  id: string
  kind: string
  label: string
  project_id?: string | null
  meta: Record<string, unknown>
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  /** POST /api/jobs/{id}/cancel is allowed while the job runs. */
  cancellable?: boolean
  progress: number | null
  message: string
  logs: string[]
  result?: unknown
  error?: string | null
  created: string
  finished?: string | null
}

export interface ProjectState {
  id: string
  title: string
  root: string
  short_root: string
  /** Absolute output folder; take and notebook output `file` paths are relative to it. */
  audio_root?: string
  config_path: string
  script: string
  export_dir: string
  short_export_dir: string
  vault_note: string
  target_lufs: number
  editable: boolean
  pronounce: Record<string, string>
  version: string
  lines: ScriptLine[]
  takes: Record<string, CastTake>
  raw_takes: Array<Record<string, unknown>>
  files: Record<string, Record<string, TakeRecord>>
  picks: Record<string, string>
  notes: Record<string, string>
  hidden: Record<string, string[]>
  messages: StudioMessage[]
  refs: RefClip[]
  notebooks: NotebookSummary[]
  exports: ExportFile[]
  jobs: Job[]
  engines: HubEngine[]
}

export interface Preset {
  id: string
  name: string
  engine: string
  provider_type: 'local' | 'cloud'
  settings: Record<string, unknown>
  seed: number
  description: string
  tags: string[]
  created: string
  updated: string
}

export interface Preferences {
  theme: 'dark' | 'light'
  target_lufs: number
  cloud_consent: Record<string, boolean>
  default_project_root: string
  /** Where Download & Install puts model weights; null/absent: the default ~/.tts-takes/models. */
  models_dir?: string | null
}

export interface BrowseResult {
  path: string
  short_path: string
  parent: string | null
  is_project: boolean
  dirs: Array<{ name: string; path: string; is_project: boolean }>
  bookmarks: Array<{ label: string; path: string }>
}

export interface ActiveTrack {
  review?: ReviewSource
  regions?: RegionNote[]
  blind?: boolean
  id: string
  title: string
  subtitle?: string
  engine?: string
  providerType?: 'local' | 'cloud'
  url: string
  lufs?: number
  peakDb?: number
  dur?: number
  outline?: number[]
}
