import React, { useCallback, useEffect, useLayoutEffect, useRef } from 'react'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import type { ActiveTrack } from '@/types'
import { cn } from './ui'

export interface InteractiveWaveformProps {
  track: ActiveTrack
  height?: number
  className?: string
  maxDuration?: number | null
  timeScaleMax?: number
  pauses?: Array<[number, number]>
  variant?: 'lane' | 'transport'
  onActivate?: () => void
  onMarker?: (id: string) => void
}

/** `m:ss.cc` */
export function formatTime(sec: number): string {
  const s = Number.isFinite(sec) && sec > 0 ? sec : 0
  const totalCs = Math.round(s * 100)
  const m = Math.floor(totalCs / 6000)
  const rem = totalCs - m * 6000
  const ss = Math.floor(rem / 100)
  const cs = rem % 100
  return `${m}:${String(ss).padStart(2, '0')}.${String(cs).padStart(2, '0')}`
}

interface Palette {
  base: string
  prog: string
  warn: string
  warnSoft: string
  accent: string
  accentSoft: string
  fg: string
}

const BAR_W = 2
const BAR_GAP = 1
const DRAG_THRESHOLD = 4

function readPalette(el: Element): Palette {
  const cs = getComputedStyle(el)
  const v = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback
  return {
    base: v('--wave-base', '#3a425a'),
    prog: v('--wave-prog', '#818cf8'),
    warn: v('--warn', '#fbbf24'),
    warnSoft: v('--warn-soft', 'rgba(251,191,36,0.14)'),
    accent: v('--accent', '#6366f1'),
    accentSoft: v('--accent-soft', 'rgba(99,102,241,0.16)'),
    fg: v('--fg', '#f3f4f8'),
  }
}

export function InteractiveWaveform({
  track,
  height = 36,
  className,
  maxDuration = null,
  timeScaleMax,
  pauses,
  variant = 'lane',
  onActivate,
  onMarker,
}: InteractiveWaveformProps): React.JSX.Element {
  const isActive = useAudioSelector((s) => s.track?.id === track.id)
  const isPlaying = useAudioSelector((s) => s.track?.id === track.id && s.playing)
  const activeDur = useAudioSelector((s) => (s.track?.id === track.id ? s.duration : 0))
  const loopStart = useAudioSelector((s) => (s.track?.id === track.id ? s.loopStart : null))
  const loopEnd = useAudioSelector((s) => (s.track?.id === track.id ? s.loopEnd : null))
  const loopEnabled = useAudioSelector((s) => s.track?.id === track.id && s.loopEnabled)

  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  const sizeRef = useRef({ w: 0, h: 0, dpr: 1 })
  const paletteRef = useRef<Palette | null>(null)
  const hoverXRef = useRef<number | null>(null)
  const dragRef = useRef<{ startX: number; curX: number; dragging: boolean; pointerId: number } | null>(null)

  const dur = (activeDur > 0 ? activeDur : track.dur) || 0
  const scale = timeScaleMax && timeScaleMax > 0 ? timeScaleMax : dur

  // Latest render inputs for the imperative draw (rAF reads these, never React state).
  const inputs = {
    outline: track.outline,
    regions: track.regions,
    dur,
    scale,
    maxDuration,
    pauses,
    isActive,
    loopStart,
    loopEnd,
    loopEnabled,
    variant,
  }
  const inputsRef = useRef(inputs)
  inputsRef.current = inputs

  const draw = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const { w, h, dpr } = sizeRef.current
    if (w <= 0 || h <= 0) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    if (!paletteRef.current) paletteRef.current = readPalette(canvas)
    const pal = paletteRef.current
    const p = inputsRef.current

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, w, h)

    const sc = p.scale > 0 ? p.scale : 1
    const xOf = (t: number) => (t / sc) * w
    const t = p.isActive ? audioEngine.getTime() : null
    const trackW = p.dur > 0 ? Math.min(1, p.dur / sc) * w : w
    const mid = h / 2
    const maxBarH = h - 4

    // Pause bands (recessed)
    const pz = p.pauses ?? []
    if (pz.length) {
      ctx.fillStyle = 'rgba(0,0,0,0.10)'
      for (const [a, b] of pz) {
        const x0 = xOf(a)
        const x1 = xOf(b)
        if (x1 > x0) ctx.fillRect(x0, 1, x1 - x0, h - 2)
      }
    }

    // Loop band
    if (p.isActive && p.loopStart !== null && p.loopEnd !== null) {
      const x0 = xOf(p.loopStart)
      const x1 = xOf(p.loopEnd)
      ctx.globalAlpha = p.loopEnabled ? 1 : 0.45
      ctx.fillStyle = pal.accentSoft
      ctx.fillRect(x0, 0, x1 - x0, h)
      ctx.fillStyle = pal.accent
      ctx.fillRect(Math.round(x0), 0, 1, h)
      ctx.fillRect(Math.round(x1) - 1, 0, 1, h)
      ctx.globalAlpha = 1
    }

    // Drag preview
    const drag = dragRef.current
    if (drag && drag.dragging) {
      const x0 = Math.min(drag.startX, drag.curX)
      const x1 = Math.max(drag.startX, drag.curX)
      ctx.fillStyle = pal.accentSoft
      ctx.fillRect(x0, 0, x1 - x0, h)
    }

    // Over-max tint
    const maxX =
      typeof p.maxDuration === 'number' && p.maxDuration > 0 && p.maxDuration < sc ? xOf(p.maxDuration) : null
    if (maxX !== null) {
      ctx.fillStyle = pal.warnSoft
      ctx.fillRect(maxX, 0, w - maxX, h)
    }

    // Bars
    const step = BAR_W + BAR_GAP
    const n = Math.max(1, Math.floor((trackW + BAR_GAP) / step))
    const raw = p.outline && p.outline.length > 0 ? p.outline : null
    const progX = t !== null ? xOf(t) : -1
    const radius = BAR_W / 2
    for (let i = 0; i < n; i++) {
      const x = i * step
      let amp = 0.12
      if (raw) {
        const a = Math.floor((i * raw.length) / n)
        const b = Math.max(a + 1, Math.floor(((i + 1) * raw.length) / n))
        amp = 0
        for (let j = a; j < b && j < raw.length; j++) amp = Math.max(amp, raw[j] || 0)
      }
      const center = x + BAR_W / 2
      const tc = (center / w) * sc
      let inPause = false
      for (const [pa, pb] of pz) {
        if (tc >= pa && tc <= pb) {
          inPause = true
          break
        }
      }
      const bh = Math.max(2, Math.min(1, amp) * maxBarH)
      const played = progX >= 0 && center <= progX
      const over = maxX !== null && center > maxX
      ctx.fillStyle = over ? pal.warn : played ? pal.prog : pal.base
      ctx.globalAlpha = (inPause ? 0.35 : 1) * (over && !played ? 0.55 : 1)
      ctx.beginPath()
      ctx.roundRect(x, mid - bh / 2, BAR_W, bh, radius)
      ctx.fill()
    }
    ctx.globalAlpha = 1

    // Max line (crisp dashed)
    if (maxX !== null) {
      const xl = Math.round(maxX) + 0.5
      ctx.strokeStyle = pal.warn
      ctx.lineWidth = 1
      ctx.setLineDash([3, 3])
      ctx.beginPath()
      ctx.moveTo(xl, 0)
      ctx.lineTo(xl, h)
      ctx.stroke()
      ctx.setLineDash([])
    }

    // A thin marker keeps the waveform and the current selection readable.
    ctx.fillStyle = pal.warn
    for (const region of p.regions || []) {
      const left = xOf(region.start_s)
      ctx.globalAlpha = 0.11
      ctx.fillRect(left, 1, Math.max(2, xOf(region.end_s) - left), h - 2)
      ctx.globalAlpha = 1
      ctx.fillRect(left, h - 3, Math.max(2, xOf(region.end_s) - left), 3)
    }

    // Playhead
    if (t !== null && progX >= 0) {
      ctx.fillStyle = pal.fg
      ctx.globalAlpha = 0.9
      ctx.fillRect(Math.round(progX) - 0.75, 0, 1.5, h)
      ctx.globalAlpha = 1
    }

    // Hover cursor
    const hx = hoverXRef.current
    if (hx !== null) {
      ctx.fillStyle = pal.fg
      ctx.globalAlpha = 0.4
      ctx.fillRect(Math.round(hx), 0, 1, h)
      ctx.globalAlpha = 1
    }
  }, [])

  // Size / DPR
  useLayoutEffect(() => {
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!wrap || !canvas) return
    const resize = () => {
      const rect = wrap.getBoundingClientRect()
      const dpr = window.devicePixelRatio || 1
      const w = Math.max(0, rect.width)
      const h = Math.max(0, rect.height)
      sizeRef.current = { w, h, dpr }
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      canvas.style.width = `${w}px`
      canvas.style.height = `${h}px`
      draw()
    }
    resize()
    const ro = new ResizeObserver(resize)
    ro.observe(wrap)
    const mq = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`)
    mq.addEventListener('change', resize)
    return () => {
      ro.disconnect()
      mq.removeEventListener('change', resize)
    }
  }, [draw])

  // Theme changes → re-read CSS vars
  useEffect(() => {
    const mo = new MutationObserver(() => {
      paletteRef.current = null
      draw()
    })
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style', 'data-theme'] })
    return () => mo.disconnect()
  }, [draw])

  // Redraw after any (rare) React render
  useLayoutEffect(() => {
    draw()
  })

  // Own rAF loop while this track is the active playing track
  useEffect(() => {
    if (!isPlaying) return
    let id = 0
    const loop = () => {
      draw()
      id = requestAnimationFrame(loop)
    }
    id = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(id)
  }, [isPlaying, draw])

  // Seek / stop while paused → redraw
  const playingRef = useRef(isPlaying)
  playingRef.current = isPlaying
  useEffect(() => {
    if (!isActive) return
    return audioEngine.subscribeTime(() => {
      if (!playingRef.current) draw()
    })
  }, [isActive, draw])

  // ---------------------------------------------------------------- pointer

  const localX = (clientX: number) => {
    const rect = wrapRef.current?.getBoundingClientRect()
    if (!rect) return 0
    return Math.max(0, Math.min(rect.width, clientX - rect.left))
  }

  const xToTime = (x: number) => {
    const { w } = sizeRef.current
    const p = inputsRef.current
    if (w <= 0 || p.scale <= 0) return 0
    const t = (x / w) * p.scale
    return Math.max(0, Math.min(t, p.dur > 0 ? p.dur : t))
  }

  // The lower half opens the highlighted note. The upper half stays seekable, even on long notes.
  const markerAt = (x: number, y: number) => {
    if (!onMarker || !wrapRef.current || y < wrapRef.current.getBoundingClientRect().bottom - height / 2) return
    const time = xToTime(x)
    const margin = 4 * scale / Math.max(1, sizeRef.current.w)
    return track.regions?.find(r => time >= r.start_s - margin && time <= r.end_s + margin)
  }
  const updateTip = (x: number | null, marker?: string) => {
    const tip = tipRef.current
    if (!tip) return
    if (x === null || inputsRef.current.dur <= 0) {
      tip.style.opacity = '0'
      return
    }
    const { w } = sizeRef.current
    tip.textContent = marker || formatTime(xToTime(x))
    tip.style.opacity = '1'
    tip.style.maxWidth = w + 'px'
    const half = tip.offsetWidth / 2
    tip.style.left = `${Math.max(half, Math.min(w - half, x))}px`
  }

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    const x = localX(e.clientX)
    dragRef.current = { startX: x, curX: x, dragging: false, pointerId: e.pointerId }
    e.currentTarget.setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const x = localX(e.clientX)
    hoverXRef.current = x
    const d = dragRef.current
    if (d && d.pointerId === e.pointerId) {
      d.curX = x
      if (!d.dragging && Math.abs(x - d.startX) > DRAG_THRESHOLD) d.dragging = true
    }
    updateTip(x, !d ? markerAt(x, e.clientY)?.text : undefined)
    draw()
  }

  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current
    dragRef.current = null
    if (!d || d.pointerId !== e.pointerId) return
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
    const x = localX(e.clientX)
    const active = inputsRef.current.isActive
    if (d.dragging) {
      const a = xToTime(Math.min(d.startX, x))
      const b = xToTime(Math.max(d.startX, x))
      if (b > a) audioEngine.selectRange(track, a, b)
    } else {
      const marker = markerAt(x, e.clientY)
      if (marker && onMarker) {
        updateTip(null)
        onActivate?.()
        onMarker(marker.id)
        return
      }
      const t = xToTime(x)
      if (active) {
        audioEngine.seek(t)
        if (!audioEngine.getSnapshot().playing) audioEngine.togglePlayPause()
      } else {
        audioEngine.play(track, t)
      }
    }
    onActivate?.()
    draw()
  }

  const onPointerCancel = () => {
    dragRef.current = null
    draw()
  }

  const onPointerLeave = () => {
    hoverXRef.current = null
    updateTip(null)
    draw()
  }

  const onDoubleClick = () => {
    if (inputsRef.current.isActive) audioEngine.clearLoop()
  }

  const transport = variant === 'transport'

  return (
    <div
      ref={wrapRef}
      className={cn(
        'relative w-full select-none cursor-pointer touch-none',
        transport ? 'rounded-md' : 'tt-wave rounded-lg',
        isActive && !transport && 'bg-[var(--accent-soft)]/40',
        className,
      )}
      style={{ height }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onPointerLeave={onPointerLeave}
      onDoubleClick={onDoubleClick}
      aria-label={`Waveform: ${track.title}`}
      title={`Click to play · Drag to loop${track.review ? ' or add a note' : ''} · Double-click to clear`}
    >
      <canvas ref={canvasRef} className="absolute inset-0 block pointer-events-none" />
      <div
        ref={tipRef}
        className={cn(
          'absolute truncate -translate-x-1/2 px-1.5 py-0.5 rounded bg-[var(--fg)] text-[var(--bg)] font-mono text-[10px] leading-none tabular-nums pointer-events-none shadow z-10 whitespace-nowrap transition-opacity duration-75',
          transport ? '-top-5' : '-top-4',
        )}
        style={{ opacity: 0, left: 0 }}
      />
    </div>
  )
}
