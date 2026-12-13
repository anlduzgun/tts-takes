/**
 * Agent collaboration helpers: who is an agent, how to label one, open critiques, "Try fix" payloads, and the
 * Markdown brief a human pastes into any agent (Claude Code, Codex CLI, Gemini CLI, Antigravity, Cursor, …).
 * Agent proposes, human decides: briefs ask for forks and critiques, never for picks.
 *
 * Pure and dependency-free (no `@/` aliases, no JSX) so `node --test` can import it directly.
 * Inputs are minimal structural types, so plain objects (and the full ProjectState / Notebook types) both fit.
 */
import type { AgentCritique, RegionNote } from '../types'

/** Authors that mean "the human or Studio itself" (a missing author is the human too). */
const NON_AGENT_AUTHORS = new Set(['you', 'config', 'notebook', 'studio', 'tts-takes', 'page'])

const KNOWN_AGENTS: Record<string, string> = {
  claude: 'Claude',
  codex: 'Codex',
  antigravity: 'Antigravity',
  gemini: 'Gemini',
  cursor: 'Cursor',
}

const ACRONYMS = new Set(['ai', 'cli', 'gpt', 'llm', 'mcp'])

/** True for a non-empty author that is not the human / Studio ('you', 'config', 'notebook', …). */
export function isAgentAuthor(by?: string | null): boolean {
  const slug = (by ?? '').trim().toLowerCase()
  return slug !== '' && !NON_AGENT_AUTHORS.has(slug)
}

/** 'codex' → 'Codex', 'claude-code' → 'Claude Code', 'codex-cli' → 'Codex CLI', '' → 'Agent'. */
export function formatAgentLabel(by: string): string {
  const raw = (by ?? '').trim()
  if (!raw) return 'Agent'
  const known = KNOWN_AGENTS[raw.toLowerCase()]
  if (known) return known
  const words = raw.split(/[-_\s]+/).filter(Boolean)
  if (words.length > 1) {
    return words
      .map((w) => {
        const lower = w.toLowerCase()
        if (ACRONYMS.has(lower)) return lower.toUpperCase()
        return KNOWN_AGENTS[lower] ?? lower.charAt(0).toUpperCase() + lower.slice(1)
      })
      .join(' ')
  }
  return raw.charAt(0).toUpperCase() + raw.slice(1)
}

/** Critiques still waiting for the human (applied and dismissed ones stay in the file as history). */
export function openCritiques<T extends Pick<AgentCritique, 'status'>>(list?: readonly T[] | null): T[] {
  return (list ?? []).filter((c) => (c.status ?? 'open') === 'open')
}

/** The critique's time range when it has a valid one. */
export function critiqueRange(c: Pick<AgentCritique, 'start_s' | 'end_s'>): [number, number] | null {
  const { start_s: a, end_s: b } = c
  return typeof a === 'number' && typeof b === 'number' && Number.isFinite(a) && Number.isFinite(b) && b > a
    ? [a, b]
    : null
}

/** "1.20s–1.90s" */
export function formatRange(start: number, end: number): string {
  return `${start.toFixed(2)}s–${end.toFixed(2)}s`
}

export interface CritiqueFix {
  settings?: Record<string, unknown>
  text?: string
  engine?: string
}

/** What "Try fix" changes: only the suggestions the agent actually made (no null keys). */
export function critiqueFix(
  c: Pick<AgentCritique, 'suggested_settings' | 'suggested_text' | 'suggested_engine'>,
): CritiqueFix {
  const fix: CritiqueFix = {}
  const s = c.suggested_settings
  if (s && typeof s === 'object' && !Array.isArray(s) && Object.keys(s).length > 0) fix.settings = { ...s }
  if (typeof c.suggested_text === 'string' && c.suggested_text.trim()) fix.text = c.suggested_text
  if (typeof c.suggested_engine === 'string' && c.suggested_engine.trim()) fix.engine = c.suggested_engine.trim()
  return fix
}

export function hasSuggestion(c: Pick<AgentCritique, 'suggested_settings' | 'suggested_text' | 'suggested_engine'>): boolean {
  return Object.keys(critiqueFix(c)).length > 0
}

/** Short human summary of a fix: "speed=0.92 · new text · engine kokoro". */
export function describeFix(fix: CritiqueFix): string {
  const bits: string[] = []
  if (fix.settings) bits.push(compactSettings(fix.settings))
  if (fix.text) bits.push(`text “${clip(fix.text, 60)}”`)
  if (fix.engine) bits.push(`engine ${fix.engine}`)
  return bits.filter(Boolean).join(' · ')
}

// ------------------------------------------------------------------------------------------------ briefs

export interface BriefProject {
  id: string
  title?: string | null
  /** Absolute output folder; take / output `file` paths are relative to it. */
  audio_root?: string | null
}

export interface BriefTake {
  file?: string
  engine?: string
  settings?: Record<string, unknown>
  seed?: number
  text?: string
  source_text?: string
  by?: string
  origin?: string
  parent?: string | null
  created?: string
  dur?: number
  lufs?: number
  regions?: RegionNote[]
  critiques?: AgentCritique[]
}

export interface BriefOutput extends BriefTake {
  id: string
  label?: string
  hidden?: boolean
  starred?: boolean
  /** Whole-take note. */
  note?: string
  promoted_line?: string | null
}

export interface BriefNotebook {
  id: string
  title?: string | null
}

export interface BriefCell {
  id: string
  title?: string | null
  text?: string
  max?: number | null
  by?: string
  outputs?: BriefOutput[]
}

export interface BriefLine {
  id: string
  text: string
  max?: number | null
}

export interface ScriptLineBriefOptions {
  /** The take picked for export on this line. */
  picked?: string | null
  /** Hidden take names: left out of the brief (counted only). */
  hidden?: readonly string[] | null
}

function clip(s: string, n: number): string {
  const one = s.replace(/\s+/g, ' ').trim()
  return one.length > n ? one.slice(0, n - 1) + '…' : one
}

function fmtValue(v: unknown): string {
  if (typeof v === 'string') return clip(v, 120)
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  try {
    return clip(JSON.stringify(v), 120)
  } catch {
    return String(v)
  }
}

/** "voice=af_heart, speed=0.95" (empty values skipped). */
export function compactSettings(settings?: Record<string, unknown> | null): string {
  return Object.entries(settings ?? {})
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `${k}=${fmtValue(v)}`)
    .join(', ')
}

/** Absolute audio path when the project's output folder is known, else the stored relative path. */
export function audioPath(audioRoot: string | null | undefined, file: string | undefined): string {
  if (!file) return ''
  if (!audioRoot || file.startsWith('/')) return file
  return `${audioRoot.replace(/\/+$/, '')}/${file.replace(/^\/+/, '')}`
}

const sec = (n: number) => n.toFixed(2)

function quoteBlock(text: string): string[] {
  const lines = (text || '').trim().split('\n')
  return lines.length && lines.some((l) => l.trim()) ? lines.map((l) => `> ${l}`) : ['> (no text yet)']
}

function authorTag(by?: string | null): string {
  return isAgentAuthor(by) ? ` [${formatAgentLabel(by as string)}]` : ''
}

/** The bullet list shared by notebook outputs and script takes. */
function takeDetails(take: BriefTake, audioRoot: string | null | undefined, baseText: string, wholeNote: string): string[] {
  const out: string[] = []
  const eng = [take.engine || 'unknown engine', compactSettings(take.settings)].filter(Boolean).join(' · ')
  out.push(`- Engine: ${eng}${typeof take.seed === 'number' ? ` · seed ${take.seed}` : ''}`)
  if (isAgentAuthor(take.by)) out.push(`- Author: ${formatAgentLabel(take.by as string)} (agent \`${take.by}\`)`)
  const measured = [
    typeof take.dur === 'number' ? `${sec(take.dur)} s` : '',
    typeof take.lufs === 'number' ? `${take.lufs.toFixed(1)} LUFS` : '',
  ].filter(Boolean)
  if (measured.length) out.push(`- Measured: ${measured.join(' · ')}`)
  const path = audioPath(audioRoot, take.file)
  if (path) out.push(`- Audio: \`${path}\``)
  if (take.parent) out.push(`- Parent: \`${take.parent}\``)
  if (take.origin && take.origin.trim()) out.push(`- Rationale: ${clip(take.origin, 240)}`)
  const ownText = (take.source_text ?? take.text ?? '').trim()
  if (ownText && ownText !== baseText.trim()) out.push(`- Text of this take: “${clip(ownText, 240)}”`)
  if (wholeNote.trim()) out.push(`- Listener note (whole take): “${clip(wholeNote, 400)}”`)
  const regions = [...(take.regions ?? [])].sort((a, b) => a.start_s - b.start_s)
  if (regions.length) {
    out.push('- Timed notes:')
    for (const r of regions) out.push(`  - ${sec(r.start_s)}–${sec(r.end_s)} s: ${clip(r.text, 400)}${authorTag(r.by)}`)
  }
  const open = openCritiques(take.critiques)
  if (open.length) {
    out.push('- Open critiques:')
    for (const c of open) {
      const range = critiqueRange(c)
      const fix = describeFix(critiqueFix(c))
      out.push(
        `  - \`${c.id}\`${authorTag(c.by)}${range ? ` ${sec(range[0])}–${sec(range[1])} s` : ''}: ${clip(c.summary, 400)}` +
          (fix ? ` → suggests ${fix}` : ''),
      )
    }
  }
  return out
}

function header(project: BriefProject, title: string): string[] {
  return [`# ${title}`, '', `- Project: **${project.title || project.id}** (\`${project.id}\`)`]
}

function audioFolder(project: BriefProject): string[] {
  return project.audio_root ? [`- Audio folder: \`${project.audio_root}\``] : []
}

/**
 * Markdown brief for one notebook synth cell: ids, text, target duration, and every visible take with its
 * engine/settings, author, measurements, audio path, lineage, rationale, notes (whole + timed) and open critiques.
 */
export function buildNotebookCellBrief(project: BriefProject, notebook: BriefNotebook, cell: BriefCell): string {
  const all = cell.outputs ?? []
  const visible = all.filter((o) => !o.hidden)
  const hiddenCount = all.length - visible.length
  const text = cell.text ?? ''
  const lines = header(project, 'tts-takes · notebook cell brief')
  lines.push(`- Notebook: **${notebook.title || notebook.id}** (\`${notebook.id}\`)`)
  lines.push(`- Cell: **${(cell.title || '').trim() || 'Untitled cell'}** (\`${cell.id}\`)${authorTag(cell.by)}`)
  if (cell.max) lines.push(`- Target duration: max ${cell.max} s`)
  lines.push(...audioFolder(project))
  lines.push('', '## Text', ...quoteBlock(text), '')
  lines.push(`## Takes (${visible.length}${hiddenCount ? `, ${hiddenCount} hidden not listed` : ''})`)
  if (!visible.length) lines.push('', 'No takes yet.')
  visible.forEach((o, i) => {
    const flags = [o.starred ? '★ starred' : '', o.promoted_line ? `in script as line [${o.promoted_line}]` : '']
      .filter(Boolean)
      .join(' · ')
    lines.push('', `### #${i + 1} ${o.label || o.engine || o.id} (\`${o.id}\`)${flags ? ` · ${flags}` : ''}`)
    lines.push(...takeDetails(o, project.audio_root, text, o.note ?? ''))
  })
  lines.push(
    '',
    '## What to do',
    `Use the \`tts-takes\` MCP server and pass \`project: "${project.id}"\`. Start with \`read_notebook\` ` +
      `(notebook \`${notebook.id}\`), use \`slice_audio\` to listen closely to a timed region, then propose: ` +
      `\`fork_notebook_output\` for a new take (explain why in one line) or \`add_critique\` for a timed, structured ` +
      `suggestion on \`{"notebook": "${notebook.id}", "cell": "${cell.id}", "output": "<output id>"}\`. ` +
      'Propose, don’t pick — the human listens and decides.',
  )
  return lines.join('\n')
}

/**
 * Markdown brief for one Script Studio line.
 * @param takes  `project.files[line.id]`: take name → take record.
 * @param notes  `project.notes`: whole-take notes keyed `"<line>/<take>"`.
 * @param opts   picked take and hidden take names (hidden takes are left out).
 */
export function buildScriptLineBrief(
  project: BriefProject,
  line: BriefLine,
  takes: Record<string, BriefTake>,
  notes: Record<string, string>,
  opts: ScriptLineBriefOptions = {},
): string {
  const hidden = new Set(opts.hidden ?? [])
  const names = Object.keys(takes ?? {})
  const visible = names.filter((n) => !hidden.has(n) || n === opts.picked)
  const hiddenCount = names.length - visible.length
  const picked = opts.picked && takes[opts.picked] ? opts.picked : null
  const lines = header(project, 'tts-takes · script line brief')
  lines.push(`- Line: \`[${line.id}]\``)
  if (line.max) lines.push(`- Target duration: max ${line.max} s`)
  lines.push(`- Picked for export: ${picked ? `\`${picked}\`` : 'none yet'}`)
  lines.push(...audioFolder(project))
  lines.push('', '## Text', ...quoteBlock(line.text), '')
  lines.push(`## Takes (${visible.length}${hiddenCount ? `, ${hiddenCount} hidden not listed` : ''})`)
  if (!visible.length) lines.push('', 'No takes yet.')
  for (const name of visible) {
    const rec = takes[name]
    lines.push('', `### ${name}${name === picked ? ' · ✓ picked' : ''}`)
    lines.push(...takeDetails(rec, project.audio_root, line.text, notes?.[`${line.id}/${name}`] ?? ''))
  }
  lines.push(
    '',
    '## What to do',
    `Use the \`tts-takes\` MCP server and pass \`project: "${project.id}"\`. Read every note with timestamps and ` +
      `audio paths via \`listening_notes\`, use \`slice_audio\` to listen closely to a timed region, then propose: ` +
      `\`make_take\` for a new take on line \`${line.id}\` (explain why in its note) or \`add_critique\` for a timed, ` +
      `structured suggestion on \`{"line": "${line.id}", "take": "<take name>"}\`. ` +
      'Propose, don’t pick — the human listens and decides.',
  )
  return lines.join('\n')
}
