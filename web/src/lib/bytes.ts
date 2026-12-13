/**
 * Disk sizes and paths for display. Pure (no `@/` aliases, no JSX) so `node --test` can import it directly.
 */

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const

/**
 * Decimal (SI) size, as macOS Finder shows it: "0 B", "999 B", "5 KB", "2.4 MB", "353 MB", "1.3 GB", "120 GB".
 * KB are whole; below 10 MB (and below 100 GB) one decimal is kept when it says something.
 */
export function formatBytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n) || n < 1) return '0 B'
  let unit = 0
  let value = n
  for (;;) {
    const decimals = unit < 2 ? 0 : value < 10 || (unit > 2 && value < 100) ? 1 : 0
    const shown = Number(value.toFixed(decimals)) // Number() drops a trailing ".0"
    if (shown < 1000 || unit === UNITS.length - 1) return `${shown} ${UNITS[unit]}`
    value /= 1000
    unit++
  }
}

/** "353 MB weights · 130 MB env"; zero parts are left out, '' when there is nothing on disk. */
export function diskFootprint(weightsBytes: number | null | undefined, venvBytes: number | null | undefined): string {
  const parts: string[] = []
  if ((weightsBytes ?? 0) >= 1) parts.push(`${formatBytes(weightsBytes)} weights`)
  if ((venvBytes ?? 0) >= 1) parts.push(`${formatBytes(venvBytes)} env`)
  return parts.join(' · ')
}

/**
 * "/Users/ada/.tts-takes/models/piper" → "~/.tts-takes/models/piper". Uses `home` (the user's home folder) when
 * given, else any /Users/<name> or /home/<name> prefix.
 */
export function shortenHome(path: string | null | undefined, home?: string | null): string {
  if (!path) return ''
  const h = home?.replace(/\/+$/, '')
  if (h && (path === h || path.startsWith(`${h}/`))) return `~${path.slice(h.length)}`
  return path.replace(/^\/(?:Users|home)\/[^/]+(?=\/|$)/, '~')
}
