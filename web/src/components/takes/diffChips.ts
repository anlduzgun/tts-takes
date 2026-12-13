/**
 * Pure helpers for take lanes: "what changed vs the parent take" chips and
 * parent/child lineage ordering. Data-source agnostic (notebook outputs,
 * script takes, anything with engine/settings/seed/text).
 */

export interface TakeDiffSource {
  engine?: string | null
  settings?: Record<string, unknown> | null
  seed?: number | null
  text?: string | null
  emphasis?: Record<string, number> | null
}

export interface DiffChip {
  key: string
  label: string
}

const KEY_LABELS: Record<string, string> = {
  style_prompt: 'style',
  ref: 'ref',
  cfg_weight: 'cfg',
  exaggeration: 'exag',
}

function keyLabel(k: string): string {
  return KEY_LABELS[k] ?? k.replace(/_/g, ' ')
}

function same(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if ((a === null || a === undefined || a === '') && (b === null || b === undefined || b === '')) return true
  if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) < 1e-9
  try {
    return JSON.stringify(a) === JSON.stringify(b)
  } catch {
    return false
  }
}

function fmtNum(n: number): string {
  if (Number.isInteger(n)) return n.toFixed(1)
  return String(Math.round(n * 1000) / 1000)
}

function fmtVal(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'number') return fmtNum(v)
  if (typeof v === 'boolean') return v ? 'on' : 'off'
  return String(v)
}

/** Values short enough to show inline as `a→b`; longer strings collapse to "edited". */
function isShort(v: unknown): boolean {
  if (v === null || v === undefined || typeof v === 'number' || typeof v === 'boolean') return true
  if (typeof v === 'string') return v.length <= 18 && v.trim().split(/\s+/).length <= 2
  return false
}

function normText(t: string | null | undefined): string {
  return (t || '').replace(/\s+/g, ' ').trim()
}

/**
 * Chips describing how `child` differs from `parent`, e.g.
 * `engine kokoro→gemini-tts`, `voice am_adam→bf_emma`, `speed 1.0→0.9`,
 * `seed 7→412`, `style edited`, `text edited`, `emphasis edited`.
 * Fields that are null/undefined on the child are treated as "inherited" (no chip).
 */
export function computeDiffChips(parent: TakeDiffSource, child: TakeDiffSource): DiffChip[] {
  const chips: DiffChip[] = []
  const engineChanged = Boolean(child.engine && parent.engine && child.engine !== parent.engine)
  if (engineChanged) chips.push({ key: 'engine', label: `engine ${parent.engine}→${child.engine}` })

  const ps = parent.settings || {}
  const cs = child.settings || {}
  const keys = Array.from(new Set([...Object.keys(ps), ...Object.keys(cs)]))
  // voice first, then the rest in a stable order
  keys.sort((a, b) => (a === 'voice' ? -1 : b === 'voice' ? 1 : a.localeCompare(b)))
  for (const k of keys) {
    // With a different engine the whole settings dict differs; only voice is meaningful.
    if (engineChanged && k !== 'voice') continue
    if (!(k in cs)) continue
    const a = ps[k]
    const b = cs[k]
    if (same(a, b)) continue
    if (isShort(a) && isShort(b)) chips.push({ key: `s:${k}`, label: `${keyLabel(k)} ${fmtVal(a)}→${fmtVal(b)}` })
    else chips.push({ key: `s:${k}`, label: `${keyLabel(k)} edited` })
  }

  if (child.seed !== null && child.seed !== undefined && !same(parent.seed, child.seed)) {
    chips.push({ key: 'seed', label: `seed ${parent.seed ?? '—'}→${child.seed}` })
  }
  if (child.text !== null && child.text !== undefined && normText(parent.text) !== normText(child.text)) {
    chips.push({ key: 'text', label: 'text edited' })
  }
  if (child.emphasis !== null && child.emphasis !== undefined && !same(parent.emphasis || {}, child.emphasis || {})) {
    chips.push({ key: 'emphasis', label: 'emphasis edited' })
  }
  return chips
}

export interface LineageNode<T> {
  item: T
  id: string
  parentId: string | null
  /** 0 = root. */
  depth: number
  /** Last sibling under its parent (draw └ instead of ├). */
  isLast: boolean
  /** For each ancestor level 1..depth-1: true if a vertical guide line continues there. */
  guides: boolean[]
}

/**
 * Order items as a depth-first tree (children right after their parent, original
 * order preserved among siblings). Items whose parent isn't in `items` are roots.
 */
export function buildLineage<T>(
  items: T[],
  getId: (item: T) => string,
  getParentId: (item: T) => string | null | undefined,
): Array<LineageNode<T>> {
  const ids = new Set(items.map(getId))
  const children = new Map<string, T[]>()
  const roots: T[] = []
  for (const it of items) {
    const pid = getParentId(it)
    if (pid && ids.has(pid) && pid !== getId(it)) {
      const arr = children.get(pid) || []
      arr.push(it)
      children.set(pid, arr)
    } else {
      roots.push(it)
    }
  }
  const out: Array<LineageNode<T>> = []
  const seen = new Set<string>()
  const walk = (list: T[], depth: number, guides: boolean[], parentId: string | null) => {
    list.forEach((it, i) => {
      const id = getId(it)
      if (seen.has(id)) return
      seen.add(id)
      const isLast = i === list.length - 1
      out.push({ item: it, id, parentId, depth, isLast, guides })
      const kids = children.get(id)
      if (kids?.length) walk(kids, depth + 1, depth === 0 ? [] : [...guides, !isLast], id)
    })
  }
  walk(roots, 0, [], null)
  // Cycles (a→b→a) never reach a root; append them flat so nothing disappears.
  for (const it of items) {
    const id = getId(it)
    if (!seen.has(id)) {
      seen.add(id)
      out.push({ item: it, id, parentId: null, depth: 0, isLast: true, guides: [] })
    }
  }
  return out
}

/** Random positive seed in the same range the backend uses. */
export function randomSeed(): number {
  return Math.floor(Math.random() * 2_000_000_000) + 1
}
