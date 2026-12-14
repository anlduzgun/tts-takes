/**
 * Singleton Studio Web Audio playback engine.
 *
 * - Single tracks at 1× play through an HTMLAudioElement routed into a MediaElementSource
 *   with BS.1770 LUFS level-matching (peak ceiling -1 dBTP).
 * - Other speeds use locally stretched buffers. Transport time stays in source seconds.
 * - A/B compare decodes both slots into AudioBuffers and runs two
 *   AudioBufferSourceNodes in parallel through per-slot GainNodes, so switching
 *   slots is a gapless 8 ms crossfade.
 * - The slow store (useSyncExternalStore) never contains the playhead; read it
 *   with `getTime()` in rAF loops or `subscribeTime()`.
 */
import { useSyncExternalStore } from 'react'
import type { ActiveTrack } from '@/types'
import { renderTempo } from './tempo.ts'

export interface AudioSnapshot {
  track: ActiveTrack | null
  playing: boolean
  duration: number
  levelMatched: boolean
  targetLufs: number
  appliedGainDb: number
  peakLimited: boolean
  playbackRate: number
  slotA: ActiveTrack | null
  slotB: ActiveTrack | null
  activeSlot: 'A' | 'B' | null
  loopStart: number | null
  loopEnd: number | null
  loopEnabled: boolean
  queue: ActiveTrack[]
  queueIndex: number
}

type Slot = 'A' | 'B'

const FADE = 0.008
const QUEUE_GAP_MS = 320
const BUFFER_CACHE_MAX = 12
const BUFFER_CACHE_BYTES = 96 * 1024 * 1024
const MAX_TEMPO_SECONDS = 180
const MIN_LOOP = 0.05

interface GainInfo {
  gain: number
  db: number
  limited: boolean
}

function gainInfo(track: ActiveTrack | null, targetLufs: number, levelMatched: boolean): GainInfo {
  if (!levelMatched || !track || typeof track.lufs !== 'number') return { gain: 1, db: 0, limited: false }
  let db = targetLufs - track.lufs
  let limited = false
  if (typeof track.peakDb === 'number') {
    const ceiling = -1.0 - track.peakDb
    if (ceiling < db) {
      db = ceiling
      limited = true
    }
  }
  db = Math.max(-24, Math.min(18, db))
  return { gain: Math.pow(10, db / 20), db, limited }
}

function computeGain(track: ActiveTrack | null, targetLufs: number, levelMatched: boolean): number {
  return gainInfo(track, targetLufs, levelMatched).gain
}

interface Gen {
  src: Record<Slot, AudioBufferSourceNode | null>
  gain: Record<Slot, GainNode>
  off: Record<Slot, number>
  anchor: number
  rate: number
}

interface SlotBuffers {
  A: { url: string; buf: AudioBuffer }
  B: { url: string; buf: AudioBuffer } | null
  rate: number
}

interface LoadOpts {
  seek?: number
  keepQueue?: boolean
  queueIndex?: number
  slot?: Slot | null
  autoplay?: boolean
  keepLoop?: boolean
  native?: boolean
  loop?: Partial<AudioSnapshot>
}

class StudioAudioEngine {
  private audio: HTMLAudioElement
  private ctx: AudioContext | null = null
  private elementGain: GainNode | null = null
  private elementUrl: string | null = null
  private pendingSeek: number | null = null
  private elementToken = 0
  private elClock: { raw: number; rawPerf: number; out: number } | null = null

  private mode: 'element' | 'buffer' = 'element'
  private bufs: SlotBuffers | null = null
  private gen: Gen | null = null
  private bufPos = 0
  private renderRequest = 0

  private bufferCache = new Map<string, AudioBuffer>()
  private pending = new Map<string, Promise<AudioBuffer | null>>()

  private listeners = new Set<() => void>()
  private timeListeners = new Set<(t: number) => void>()
  private rafId: number | null = null
  private queueTimer: number | null = null
  private lastTickT = 0

  private state: AudioSnapshot = {
    track: null,
    playing: false,
    duration: 0,
    levelMatched: true,
    targetLufs: -18.0,
    appliedGainDb: 0,
    peakLimited: false,
    playbackRate: 1.0,
    slotA: null,
    slotB: null,
    activeSlot: null,
    loopStart: null,
    loopEnd: null,
    loopEnabled: false,
    queue: [],
    queueIndex: -1,
  }

  constructor() {
    this.audio = new Audio()
    this.audio.preload = 'auto'
    this.audio.preservesPitch = true
    this.audio.crossOrigin = 'anonymous'

    this.audio.addEventListener('loadedmetadata', () => {
      if (this.pendingSeek !== null) {
        const d = this.audio.duration
        const t = Number.isFinite(d) ? Math.min(this.pendingSeek, Math.max(0, d - 0.05)) : this.pendingSeek
        this.audio.currentTime = t
        this.pendingSeek = null
      }
      if (this.mode !== 'element' || !this.state.track) return
      this.patch({ duration: Number.isFinite(this.audio.duration) ? this.audio.duration : this.state.track?.dur || 0 })
      this.emitTime()
    })
    this.audio.addEventListener('play', () => {
      if (this.mode !== 'element' || this.audio.paused || !this.state.track) return
      this.elClock = null
      this.patch({ playing: true })
      this.startTick()
    })
    this.audio.addEventListener('pause', () => {
      this.elClock = null
      if (this.mode !== 'element' || !this.audio.paused) return
      this.patch({ playing: false })
      this.stopTick()
      this.emitTime()
    })
    for (const ev of ['seeking', 'seeked', 'waiting', 'stalled', 'ratechange', 'emptied'] as const) {
      this.audio.addEventListener(ev, () => {
        this.elClock = null
      })
    }
    this.audio.addEventListener('ended', () => {
      this.elClock = null
      if (this.mode !== 'element') return
      const s = this.state
      if (s.loopEnabled && s.loopStart !== null && s.loopEnd !== null) {
        this.audio.currentTime = s.loopStart
        this.lastTickT = s.loopStart
        void this.audio.play().catch(() => {})
        return
      }
      this.finishTrack()
    })
  }

  private finishTrack() {
    this.stopTick()
    const { queue, queueIndex } = this.state
    if (queue.length > 0 && queueIndex + 1 < queue.length) {
      const nextIdx = queueIndex + 1
      this.patch({ playing: false })
      this.emitTime()
      this.queueTimer = window.setTimeout(() => {
        this.queueTimer = null
        const next = this.state.queue[nextIdx]
        if (next) this.loadAndPlay(next, { keepQueue: true, queueIndex: nextIdx })
      }, QUEUE_GAP_MS)
    } else {
      if (this.mode === 'element') this.audio.currentTime = 0
      else this.bufPos = 0
      this.lastTickT = 0
      this.patch({ playing: false, queue: [], queueIndex: -1 })
      this.emitTime()
    }
  }

  // ---------------------------------------------------------------- store

  private patch(p: Partial<AudioSnapshot>) {
    const next = { ...this.state, ...p }
    const info = gainInfo(next.track, next.targetLufs, next.levelMatched)
    next.appliedGainDb = info.db
    next.peakLimited = info.limited
    this.state = next
    for (const l of this.listeners) l()
  }

  subscribe = (cb: () => void) => {
    this.listeners.add(cb)
    return () => {
      this.listeners.delete(cb)
    }
  }

  getSnapshot = () => this.state

  subscribeTime = (cb: (t: number) => void) => {
    this.timeListeners.add(cb)
    return () => {
      this.timeListeners.delete(cb)
    }
  }

  getTime = (): number => {
    if (this.mode === 'buffer') {
      if (this.gen && this.state.playing && this.ctx) {
        const slot = this.sourceSlot()
        return Math.max(0, Math.min(this.genPos(this.gen, slot), this.state.duration || Infinity))
      }
      return this.bufPos
    }
    if (this.pendingSeek !== null) return this.pendingSeek
    const raw = this.audio.currentTime || 0
    if (this.audio.paused || this.audio.ended || this.audio.readyState < 3) {
      this.elClock = null
      return raw
    }
    const now = (typeof performance !== 'undefined' ? performance.now() : Date.now()) / 1000
    const rate = this.audio.playbackRate || 1
    const dur = Number.isFinite(this.audio.duration) ? this.audio.duration : this.state.duration || Infinity
    if (!this.elClock) {
      this.elClock = { raw, rawPerf: now, out: Math.min(raw, dur) }
      return this.elClock.out
    }
    if (raw !== this.elClock.raw) {
      const jumped = Math.abs(raw - this.elClock.out) > 0.35 || raw < this.elClock.raw
      const out = Math.min(jumped ? raw : Math.max(raw, this.elClock.out), dur)
      this.elClock = { raw, rawPerf: now, out }
      return out
    }
    // Interpolate smoothly between coarse HTMLAudioElement.currentTime ticks (especially under
    // createMediaElementSource at 1.0x), capped at +0.30s so a real buffer stall never runs away.
    const target = raw + Math.min(0.3, Math.max(0, now - this.elClock.rawPerf) * rate)
    const out = Math.min(Math.max(this.elClock.out, target), dur)
    this.elClock = { raw, rawPerf: this.elClock.rawPerf, out }
    return out
  }

  private emitTime() {
    if (this.timeListeners.size === 0) return
    const t = this.getTime()
    for (const cb of this.timeListeners) cb(t)
  }

  // ---------------------------------------------------------------- web audio

  private ensureCtx(resume: boolean): AudioContext | null {
    if (!this.ctx) {
      try {
        const AC =
          window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
        this.ctx = new AC()
        const src = this.ctx.createMediaElementSource(this.audio)
        this.elementGain = this.ctx.createGain()
        src.connect(this.elementGain)
        this.elementGain.connect(this.ctx.destination)
      } catch {
        this.ctx = null
        this.elementGain = null
      }
    }
    if (resume && this.ctx && this.ctx.state === 'suspended') void this.ctx.resume()
    return this.ctx
  }

  private applyGain() {
    const s = this.state
    if (this.mode === 'element') {
      const g = computeGain(s.track, s.targetLufs, s.levelMatched)
      if (this.elementGain && this.ctx) {
        const now = this.ctx.currentTime
        const p = this.elementGain.gain
        p.cancelScheduledValues(now)
        p.setValueAtTime(p.value, now)
        p.setTargetAtTime(g, now, 0.015)
      } else {
        this.audio.volume = Math.max(0, Math.min(1, g))
      }
      return
    }
    if (this.gen && this.ctx) {
      const now = this.ctx.currentTime
      for (const slot of ['A', 'B'] as const) {
        const g = this.gen.gain[slot]
        g.gain.cancelScheduledValues(now)
        g.gain.setValueAtTime(g.gain.value, now)
        g.gain.linearRampToValueAtTime(this.slotLevel(slot, s.activeSlot), now + FADE)
      }
    }
  }

  private slotTrack(slot: Slot): ActiveTrack | null {
    return slot === 'A' ? this.state.slotA : this.state.slotB
  }

  // A solo buffer uses source A even when the take is pinned as B.
  private sourceSlot(): Slot {
    return this.bufs?.B ? this.state.activeSlot ?? 'A' : 'A'
  }

  private slotLevel(slot: Slot, active: Slot | null): number {
    if (!this.bufs?.B) {
      return slot === 'A' ? computeGain(this.state.track, this.state.targetLufs, this.state.levelMatched) : 0
    }
    if (slot !== active) return 0
    return computeGain(this.slotTrack(slot), this.state.targetLufs, this.state.levelMatched)
  }

  private slotOf(track: ActiveTrack | null): Slot | null {
    if (!track) return null
    if (this.state.slotA?.id === track.id && this.state.slotA.url === track.url) return 'A'
    if (this.state.slotB?.id === track.id && this.state.slotB.url === track.url) return 'B'
    return null
  }

  // ---------------------------------------------------------------- buffer cache

  private cached(url: string): AudioBuffer | null {
    return this.bufferCache.get(url) ?? null
  }

  private putCache(url: string, buf: AudioBuffer) {
    this.bufferCache.delete(url)
    this.bufferCache.set(url, buf)
    const bytes = (b: AudioBuffer) => b.length * b.numberOfChannels * Float32Array.BYTES_PER_ELEMENT
    let size = 0
    for (const b of this.bufferCache.values()) size += bytes(b)
    for (const [key, b] of this.bufferCache) {
      if (this.bufferCache.size <= BUFFER_CACHE_MAX && size <= BUFFER_CACHE_BYTES) break
      this.bufferCache.delete(key)
      size -= bytes(b)
    }
  }

  private bufferKey(url: string, rate: number) {
    return rate === 1 ? url : rate + '@' + url
  }

  private loadBuffer(url: string, rate: number): Promise<AudioBuffer | null> {
    const key = this.bufferKey(url, rate)
    const hit = this.cached(key)
    if (hit) {
      this.putCache(key, hit)
      return Promise.resolve(hit)
    }
    const inflight = this.pending.get(key)
    if (inflight) return inflight
    const ctx = this.ensureCtx(false)
    if (!ctx) return Promise.resolve(null)
    const decode = async () => {
      if (rate === 1) {
        const response = await fetch(url)
        if (!response.ok) return null
        return ctx.decodeAudioData(await response.arrayBuffer())
      }
      const raw = await this.loadBuffer(url, 1)
      if (!raw || raw.duration > MAX_TEMPO_SECONDS) return null
      return renderTempo(ctx, raw, rate)
    }
    const p = decode()
      .then((buf) => {
        if (buf) this.putCache(key, buf)
        return buf
      })
      .catch(() => null)
      .finally(() => this.pending.delete(key))
    this.pending.set(key, p)
    return p
  }

  private currentSlotBuffers(): SlotBuffers | null {
    const { slotA: a, slotB: b, playbackRate: rate } = this.state
    if (!a || !b) return null
    const ba = this.cached(this.bufferKey(a.url, rate))
    const bb = this.cached(this.bufferKey(b.url, rate))
    if (!ba || !bb) return null
    return { A: { url: a.url, buf: ba }, B: { url: b.url, buf: bb }, rate }
  }

  private bufsMatchSlots(): boolean {
    const b = this.bufs
    return Boolean(b?.B && b.rate === this.state.playbackRate &&
      this.state.slotA?.url === b.A.url && this.state.slotB?.url === b.B.url)
  }

  private async preparePlayback() {
    const request = ++this.renderRequest
    const { track, slotA, slotB, playbackRate: rate, queue } = this.state
    if (!track) return
    const slot = this.slotOf(track)
    const pair = slot && slotA && slotB && !queue.length
    if (!pair && rate === 1 && this.mode === 'element') return
    const [first, second] = await Promise.all([
      this.loadBuffer(pair ? slotA.url : track.url, rate),
      pair ? this.loadBuffer(slotB.url, rate) : null,
    ])
    // Use the latest position and pause state. Never revive an old take or speed.
    if (request !== this.renderRequest || this.queueTimer !== null) return
    const t = this.getTime()
    const play = this.mode === 'element' ? !this.audio.paused : this.state.playing
    if (pair && first && second) {
      this.enterBuffer(slot, t, play, {}, {
        A: { url: slotA.url, buf: first }, B: { url: slotB.url, buf: second }, rate,
      })
      return
    }
    const single = pair && slot === 'B' ? second : first
    if (single) {
      this.enterBuffer('A', t, play, {}, { A: { url: track.url, buf: single }, B: null, rate })
      return
    }
    // Streaming fallback for unsupported formats, long recordings or unavailable workers.
    this.loadAndPlay(track, { seek: t, autoplay: play, keepLoop: true, keepQueue: true, native: true })
  }

  // ---------------------------------------------------------------- buffer mode

  private genPos(gen: Gen, slot: Slot): number {
    const now = this.ctx ? this.ctx.currentTime : gen.anchor
    return gen.off[slot] + (now - gen.anchor) * gen.rate
  }

  private bufDur(slot: Slot): number {
    const source = this.bufs?.[slot]
    if (!source || !this.bufs) return 0
    return this.cached(source.url)?.duration ?? source.buf.duration * this.bufs.rate
  }

  private alignTime(t: number, fromDur: number, toDur: number): number {
    let out = t
    if (fromDur > 0 && toDur > 0) out = (t / fromDur) * toDur
    if (toDur > 0) out = Math.min(out, toDur)
    return Math.max(0, out)
  }

  private startGen(active: Slot, pos: number) {
    const ctx = this.ensureCtx(true)
    const bufs = this.bufs
    if (!ctx || !bufs) return
    const now = ctx.currentTime
    const rate = bufs.rate
    const activeDur = this.bufDur(active)
    const other: Slot = active === 'A' ? 'B' : 'A'
    const off: Record<Slot, number> = { A: 0, B: 0 }
    off[active] = pos
    off[other] = this.alignTime(pos, activeDur, this.bufDur(other))
    const mk = (slot: Slot) => {
      const g = ctx.createGain()
      g.gain.setValueAtTime(0, now)
      g.gain.linearRampToValueAtTime(this.slotLevel(slot, active), now + FADE)
      g.connect(ctx.destination)
      const buf = bufs[slot]?.buf
      let src: AudioBufferSourceNode | null = null
      if (buf && off[slot] / rate < buf.duration - 0.001) {
        src = ctx.createBufferSource()
        src.buffer = buf
        src.connect(g)
        // Animation frames can stop in a background tab. Keep Play All moving.
        if (!bufs.B) src.onended = () => {
          if (this.gen?.src.A !== src) return
          this.endBufferPlayback()
        }
        src.start(now, off[slot] / rate)
      }
      return { g, src }
    }
    const a = mk('A')
    const b = mk('B')
    this.gen = { src: { A: a.src, B: b.src }, gain: { A: a.g, B: b.g }, off, anchor: now, rate }
  }

  private endBufferPlayback() {
    const { loopEnabled, loopStart, duration } = this.state
    if (loopEnabled && loopStart !== null) {
      this.seek(loopStart)
      return
    }
    this.fadeOutGen()
    this.bufPos = duration
    this.finishTrack()
  }

  private fadeOutGen() {
    const gen = this.gen
    this.gen = null
    if (!gen || !this.ctx) return
    const now = this.ctx.currentTime
    for (const slot of ['A', 'B'] as const) {
      const g = gen.gain[slot]
      const src = gen.src[slot]
      g.gain.cancelScheduledValues(now)
      g.gain.setValueAtTime(g.gain.value, now)
      g.gain.linearRampToValueAtTime(0, now + FADE)
      if (src) {
        src.onended = () => {
          src.disconnect()
          g.disconnect()
        }
        try {
          src.stop(now + FADE + 0.004)
        } catch {
          src.disconnect()
          g.disconnect()
        }
      } else {
        window.setTimeout(() => g.disconnect(), 50)
      }
    }
  }

  private enterBuffer(
    slot: Slot, pos: number, play: boolean, extra: Partial<AudioSnapshot> = {},
    bufs = this.currentSlotBuffers(),
  ) {
    if (!bufs) return false
    const single = !bufs.B
    const track = single ? this.state.track : this.slotTrack(slot)
    if (!track) return false
    this.renderRequest++
    this.clearQueueTimer()
    if (this.mode === 'element') {
      this.mode = 'buffer'
      this.pendingSeek = null
      const token = ++this.elementToken
      if (!this.audio.paused && this.elementGain && this.ctx) {
        // Fade the element out (no click) while the buffer sources fade in.
        const now = this.ctx.currentTime
        const g = this.elementGain.gain
        g.cancelScheduledValues(now)
        g.setValueAtTime(g.value, now)
        g.linearRampToValueAtTime(0, now + FADE)
        window.setTimeout(() => {
          if (token === this.elementToken && this.mode === 'buffer') this.audio.pause()
        }, 20)
      } else {
        this.audio.pause()
      }
    }
    this.fadeOutGen()
    this.bufs = bufs
    const dur = this.bufDur(slot)
    const t = Math.max(0, Math.min(pos, dur))
    this.bufPos = t
    this.lastTickT = t
    const trackChanged = this.state.track?.id !== track.id
    this.patch({
      ...(trackChanged && !('loopStart' in extra) ? { loopStart: null, loopEnd: null, loopEnabled: false } : {}),
      ...extra,
      track,
      activeSlot: single ? this.slotOf(track) : slot,
      duration: dur,
      playing: play,
      queue: single ? this.state.queue : [],
      queueIndex: single ? this.state.queueIndex : -1,
    })
    if (play) {
      this.startGen(slot, t)
      this.startTick()
    } else {
      this.stopTick()
    }
    this.emitTime()
    return true
  }

  private exitBuffer() {
    if (this.mode !== 'buffer') return
    this.fadeOutGen()
    this.mode = 'element'
    this.bufs = null
  }

  private bufferSelect(slot: Slot) {
    const s = this.state
    const from = s.activeSlot ?? 'A'
    if (from === slot) return
    const track = this.slotTrack(slot)
    if (!track) return
    const tOld = this.getTime()
    const fromDur = this.bufDur(from)
    const toDur = this.bufDur(slot)
    const tNew = this.alignTime(tOld, fromDur, toDur)
    const loop = this.mappedLoop(fromDur, toDur)
    this.lastTickT = tNew
    if (!s.playing || !this.gen || !this.ctx) {
      this.bufPos = tNew
      this.patch({ ...loop, track, activeSlot: slot, duration: toDur })
      this.emitTime()
      return
    }
    const gen = this.gen
    const inGen = this.genPos(gen, slot)
    this.patch({ ...loop, track, activeSlot: slot, duration: toDur })
    if (gen.src[slot] && Math.abs(inGen - tNew) < 0.012 && inGen < toDur) {
      const now = this.ctx.currentTime
      for (const sl of ['A', 'B'] as const) {
        const g = gen.gain[sl]
        g.gain.cancelScheduledValues(now)
        g.gain.setValueAtTime(g.gain.value, now)
        g.gain.linearRampToValueAtTime(this.slotLevel(sl, slot), now + FADE)
      }
    } else {
      this.fadeOutGen()
      this.startGen(slot, tNew)
    }
    this.emitTime()
  }

  private mappedLoop(fromDur: number, toDur: number): Partial<AudioSnapshot> {
    const s = this.state
    if (s.loopStart === null || s.loopEnd === null) return {}
    const a = this.alignTime(s.loopStart, fromDur, toDur)
    const b = this.alignTime(s.loopEnd, fromDur, toDur)
    if (b - a < MIN_LOOP) return { loopStart: null, loopEnd: null, loopEnabled: false }
    return { loopStart: a, loopEnd: b, loopEnabled: s.loopEnabled }
  }

  private durOf(track: ActiveTrack): number {
    if (this.state.track?.id === track.id && this.state.duration > 0) return this.state.duration
    return this.cached(track.url)?.duration || track.dur || 0
  }

  // ---------------------------------------------------------------- tick

  private startTick() {
    this.stopTick()
    this.lastTickT = this.getTime()
    const tick = () => {
      this.rafId = null
      const s = this.state
      const running = this.mode === 'buffer' ? s.playing : !this.audio.paused
      if (!running) return
      let t = this.getTime()
      if (s.loopEnabled && s.loopStart !== null && s.loopEnd !== null &&
        this.lastTickT < s.loopEnd && t >= Math.min(s.loopEnd, s.duration || Infinity)) {
        this.seek(s.loopStart)
        t = s.loopStart
      } else if (this.mode === 'buffer' && s.duration > 0 && t >= s.duration) {
        this.endBufferPlayback()
        if (!this.state.playing) return
        t = this.getTime()
      }
      this.lastTickT = t
      for (const cb of this.timeListeners) cb(t)
      this.rafId = requestAnimationFrame(tick)
    }
    this.rafId = requestAnimationFrame(tick)
  }

  private stopTick() {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId)
      this.rafId = null
    }
  }

  private clearQueueTimer() {
    if (this.queueTimer !== null) {
      clearTimeout(this.queueTimer)
      this.queueTimer = null
    }
  }

  // ---------------------------------------------------------------- track loading

  private loadAndPlay(track: ActiveTrack, opts: LoadOpts = {}) {
    const autoplay = opts.autoplay ?? true
    this.clearQueueTimer()
    this.exitBuffer()
    const token = ++this.elementToken
    this.renderRequest++
    const ctx = this.ensureCtx(autoplay)
    const rate = this.state.playbackRate
    const stretch = rate !== 1 && !opts.native && ctx && typeof Worker !== 'undefined' &&
      (track.dur || 0) <= MAX_TEMPO_SECONDS
    const sameSrc = this.elementUrl === track.url
    const nextSlot = opts.slot !== undefined ? opts.slot : this.slotOf(track)
    const trackChanged = this.state.track?.id !== track.id
    const knownDur = sameSrc && Number.isFinite(this.audio.duration) ? this.audio.duration : 0
    this.patch({
      ...(trackChanged && !opts.keepLoop ? { loopStart: null, loopEnd: null, loopEnabled: false } : {}),
      ...(opts.loop ?? {}),
      track,
      duration: knownDur || track.dur || 0,
      activeSlot: nextSlot,
      queue: opts.keepQueue ? this.state.queue : [],
      queueIndex: opts.keepQueue ? (opts.queueIndex ?? this.state.queueIndex) : -1,
    })
    const target = Math.max(0, opts.seek ?? 0)
    if (stretch) {
      // Wait for the first rendered samples instead of switching algorithms mid-word.
      this.mode = 'buffer'
      this.audio.pause()
      this.pendingSeek = null
      this.stopTick()
      this.bufPos = target
      this.patch({ playing: autoplay })
      this.emitTime()
      void this.preparePlayback()
      return
    }
    if (!sameSrc) {
      this.audio.src = track.url
      this.audio.load()
      this.elementUrl = track.url
    }
    this.audio.defaultPlaybackRate = rate
    this.audio.playbackRate = rate
    this.elClock = null
    this.applyGain()
    if (this.audio.readyState >= 1 && sameSrc) {
      const d = this.audio.duration
      this.audio.currentTime = Number.isFinite(d) ? Math.min(target, Math.max(0, d - 0.05)) : target
      this.pendingSeek = null
    } else {
      this.pendingSeek = target > 0 ? target : null
    }
    this.lastTickT = target
    if (autoplay) {
      void this.audio.play().catch(() => {
        if (token === this.elementToken && this.mode === 'element') this.patch({ playing: false })
      })
    } else if (!this.audio.paused) {
      this.audio.pause()
    } else {
      this.patch({ playing: false })
    }
    this.emitTime()
    if (!opts.native && rate === 1) void this.preparePlayback()
  }

  // ---------------------------------------------------------------- public API

  play = (track: ActiveTrack, seekSeconds?: number) => {
    if (this.state.track?.id === track.id && seekSeconds === undefined) {
      this.togglePlayPause()
      return
    }
    const slot = this.slotOf(track)
    if (!slot && (track.blind || (this.state.slotA && this.state.slotB))) {
      this.patch({ slotA: null, slotB: null, activeSlot: null })
    }
    if (slot && this.enterBuffer(slot, seekSeconds ?? 0, true)) return
    this.loadAndPlay(track, { seek: seekSeconds })
  }

  playQueue = (tracks: ActiveTrack[]) => {
    if (!tracks.length) return
    this.patch({ queue: tracks, queueIndex: 0, slotA: null, slotB: null, activeSlot: null })
    this.clearLoop()
    this.loadAndPlay(tracks[0], { keepQueue: true, queueIndex: 0 })
  }

  togglePlayPause = () => {
    if (!this.state.track) return
    if (this.mode === 'buffer') {
      if (this.state.playing) {
        this.bufPos = this.getTime()
        this.fadeOutGen()
        this.stopTick()
        this.patch({ playing: false })
        this.emitTime()
      } else {
        const slot = this.sourceSlot()
        if (this.bufPos >= this.state.duration - 0.01) this.bufPos = 0
        this.clearQueueTimer()
        this.startGen(slot, this.bufPos)
        this.patch({ playing: true })
        this.startTick()
      }
      return
    }
    if (this.state.playing) {
      this.audio.pause()
    } else {
      this.ensureCtx(true)
      this.applyGain()
      void this.audio.play().catch(() => {})
    }
  }

  stop = () => {
    this.clearQueueTimer()
    if (this.mode === 'buffer') {
      this.fadeOutGen()
      this.bufPos = 0
    } else {
      this.audio.pause()
      this.pendingSeek = null
      if (this.audio.readyState >= 1) this.audio.currentTime = 0
    }
    this.stopTick()
    this.lastTickT = 0
    this.patch({ playing: false, queue: [], queueIndex: -1 })
    this.emitTime()
  }

  seek = (seconds: number) => {
    const elDur = Number.isFinite(this.audio.duration) ? this.audio.duration : 0
    const dur = this.state.duration || (this.mode === 'element' ? elDur : 0)
    const t = dur > 0 ? Math.max(0, Math.min(seconds, dur)) : Math.max(0, seconds)
    this.lastTickT = t
    if (this.mode === 'buffer') {
      this.bufPos = t
      if (this.state.playing) {
        this.fadeOutGen()
        this.startGen(this.sourceSlot(), t)
      }
    } else if (this.audio.readyState >= 1) {
      this.elClock = null
      this.audio.currentTime = t
      this.pendingSeek = null
    } else {
      this.elClock = null
      this.pendingSeek = t
    }
    this.emitTime()
  }

  setLevelMatched = (on: boolean) => {
    this.patch({ levelMatched: on })
    this.applyGain()
  }

  setTargetLufs = (lufs: number) => {
    this.patch({ targetLufs: lufs })
    this.applyGain()
  }

  setPlaybackRate = (rate: number) => {
    if (!Number.isFinite(rate) || rate < 0.5 || rate > 2 || rate === this.state.playbackRate) return
    this.patch({ playbackRate: rate })
    if (this.mode === 'element' && (!this.ctx || typeof Worker === 'undefined' ||
      this.state.duration > MAX_TEMPO_SECONDS || rate === 1)) {
      this.audio.defaultPlaybackRate = rate
      this.audio.playbackRate = rate
      if (rate !== 1) {
        this.renderRequest++
        return
      }
    }
    void this.preparePlayback()
  }

  reset = () => {
    this.renderRequest++
    this.stop()
    this.exitBuffer()
    this.audio.pause()
    this.clearLoop()
    this.patch({ track: null, duration: 0, slotA: null, slotB: null, activeSlot: null })
  }

  clearComparison = () => {
    const { track, playing } = this.state
    const t = this.getTime()
    this.patch({ slotA: null, slotB: null, activeSlot: null })
    if (this.bufs?.B && track) {
      this.loadAndPlay(track, { seek: t, autoplay: playing, keepLoop: true })
    } else if (track && !this.bufs) {
      void this.preparePlayback()
    }
  }

  setSlot = (slot: Slot, track: ActiveTrack) => {
    const remove = this.slotTrack(slot)?.id === track.id
    const other = this.slotTrack(slot === 'A' ? 'B' : 'A')
    const keep = other?.url === track.url ? null : other
    const next = remove ? null : track
    const slotA = slot === 'A' ? next : keep
    const slotB = slot === 'B' ? next : keep
    if (!slotA || !slotB) {
      this.clearComparison()
      this.patch({ slotA, slotB })
      this.patch({ activeSlot: this.slotOf(this.state.track) })
      return
    }
    // Completing a pair starts comparison. Unrelated playback never donates a loop.
    this.patch({ slotA, slotB })
    this.switchTo(this.slotOf(this.state.track) === 'A' && this.state.playing ? 'B' : 'A', { forcePlay: true })
  }

  /** Switch to `slot` from the current position (keeps play state if current track is a slot). */
  private switchTo(slot: Slot, opts: { forcePlay?: boolean } = {}) {
    const target = this.slotTrack(slot)
    if (!target) return
    if (this.mode === 'buffer' && this.bufsMatchSlots() && this.slotOf(this.state.track)) {
      this.bufferSelect(slot)
      if (opts.forcePlay && !this.state.playing) this.togglePlayPause()
      return
    }
    const cur = this.state.track
    const curIsSlot = Boolean(this.slotOf(cur))
    const playing = this.state.playing || (this.mode === 'element' && !this.audio.paused)
    const t = cur ? this.getTime() : 0
    const fromDur = cur ? this.state.duration || cur.dur || 0 : 0
    const toDur = this.durOf(target)
    const pos = curIsSlot ? this.alignTime(t, fromDur, toDur) : 0
    const loop = curIsSlot ? this.mappedLoop(fromDur, toDur) : { loopStart: null, loopEnd: null, loopEnabled: false }
    const play = opts.forcePlay || playing || !curIsSlot
    if (this.enterBuffer(slot, pos, play, loop)) return
    this.loadAndPlay(target, { seek: pos, slot, autoplay: play, keepLoop: true, loop })
  }

  compareWithCurrent = (track: ActiveTrack) => {
    const cur = this.state.track
    if (cur && !cur.blind && !track.blind && cur.id !== track.id && cur.url !== track.url) {
      this.patch({ slotA: cur, slotB: track, activeSlot: 'A' })
      this.switchTo('B', { forcePlay: true })
      return
    }
    this.play(track)
  }

  toggleAB = () => {
    if (!this.state.slotA || !this.state.slotB || !this.state.activeSlot) return
    this.selectSlot(this.state.activeSlot === 'B' ? 'A' : 'B')
  }

  selectSlot = (slot: Slot) => {
    if (!this.slotTrack(slot)) return
    if (this.state.activeSlot === slot && this.slotOf(this.state.track) === slot) return
    this.switchTo(slot)
  }

  selectRange = (track: ActiveTrack, start: number, end: number) => {
    if (this.state.track?.id !== track.id || this.state.queue.length) this.play(track, start)
    else {
      this.seek(start)
      if (!this.state.playing) this.togglePlayPause()
    }
    this.setLoop(start, end)
  }

  updateTracks = (update: (track: ActiveTrack) => ActiveTrack) => {
    const s = this.state
    const track = s.track && update(s.track)
    const slotA = s.slotA && update(s.slotA)
    const slotB = s.slotB && update(s.slotB)
    const queue = s.queue.map(update)
    if (track !== s.track || slotA !== s.slotA || slotB !== s.slotB || queue.some((item, i) => item !== s.queue[i])) {
      this.patch({ track, slotA, slotB, queue })
    }
  }

  setLoop = (start: number, end: number) => {
    let a = Math.max(0, Math.min(start, end))
    let b = Math.max(start, end)
    const dur = this.state.duration || (this.state.track ? this.durOf(this.state.track) : 0)
    if (dur > 0) {
      a = Math.min(a, dur)
      b = Math.min(b, dur)
    }
    if (b - a < MIN_LOOP) {
      b = a + MIN_LOOP
      if (dur > 0 && b > dur) {
        b = dur
        a = Math.max(0, b - MIN_LOOP)
      }
    }
    if (b - a < MIN_LOOP - 1e-6) return
    this.patch({ loopStart: a, loopEnd: b, loopEnabled: true })
    const t = this.getTime()
    if (this.state.playing && (t < a || t >= b)) this.seek(a)
  }

  clearLoop = () => {
    if (this.state.loopStart === null && !this.state.loopEnabled) return
    this.patch({ loopStart: null, loopEnd: null, loopEnabled: false })
  }

  toggleLoop = () => {
    if (this.state.loopStart === null || this.state.loopEnd === null) return
    const on = !this.state.loopEnabled
    this.patch({ loopEnabled: on })
    if (on) {
      const t = this.getTime()
      if (this.state.playing && (t < this.state.loopStart || t >= this.state.loopEnd)) this.seek(this.state.loopStart)
    }
  }

  prevCut = () => {
    const { queue, queueIndex } = this.state
    if (!queue.length) return
    const i = Math.max(0, queueIndex - 1)
    this.loadAndPlay(queue[i], { keepQueue: true, queueIndex: i })
  }

  nextCut = () => {
    const { queue, queueIndex } = this.state
    if (!queue.length) return
    const i = queueIndex + 1
    if (i >= queue.length) return
    this.loadAndPlay(queue[i], { keepQueue: true, queueIndex: i })
  }
}

export const audioEngine = new StudioAudioEngine()

export function useAudioEngine(): AudioSnapshot {
  return useSyncExternalStore(audioEngine.subscribe, audioEngine.getSnapshot)
}

/** Subscribe to a slice of the slow store. Return primitives or stable references. */
export function useAudioSelector<T>(sel: (s: AudioSnapshot) => T): T {
  return useSyncExternalStore(audioEngine.subscribe, () => sel(audioEngine.getSnapshot()))
}
