/**
 * Speech tempo using waveform similarity overlap-add (WSOLA). Anchor each
 * splice to source time, not the previous match, so timing errors cannot
 * accumulate. All channels use the same splice to keep stereo in phase.
 */
export function stretchSpeech(channels: Float32Array[], sampleRate: number, rate: number): Float32Array[] {
  const length = channels[0].length
  if (rate === 1 || length === 0) return channels
  const target = Math.max(1, Math.round(length / rate))
  const result = channels.map(() => new Float32Array(target))
  // Shrink the window too for sounds shorter than one frame.
  const hop = Math.max(1, Math.min(Math.round(sampleRate * 0.020), Math.ceil(length * 5 / 8)))
  const overlap = Math.min(Math.round(sampleRate * 0.012), length - hop)
  const radius = Math.max(1, Math.round(sampleRate * 0.009))
  const frame = hop + overlap
  const stride = Math.max(1, Math.floor(sampleRate / 12000))
  const fade = Float32Array.from({ length: overlap }, (_, i) => 0.5 - 0.5 * Math.cos(Math.PI * i / overlap))

  for (let out = 0; out < target; out += hop) {
    const count = Math.min(frame, target - out, length)
    const ideal = Math.round((out + overlap / 2) * rate - overlap / 2)
    const center = Math.min(length - count, Math.max(0, ideal))
    let best = out === 0 ? 0 : center
    if (out > 0 && count > overlap) {
      // Match on the strongest channel in the overlap, including one-sided recordings.
      let loudest = 0
      let power = 0
      for (let ch = 0; ch < channels.length; ch++) {
        let sum = 0
        for (let i = 0; i < overlap; i += stride) sum += result[ch][out + i] ** 2
        if (sum > power) { loudest = ch; power = sum }
      }
      if (power > 1e-10) {
        const reference = result[loudest]
        const input = channels[loudest]
        let score = -Infinity
        const low = Math.max(0, center - radius)
        const high = Math.min(length - count, center + radius)
        const search = (from: number, to: number, step: number) => {
          for (let offset = from; offset <= to; offset += step) {
            let dot = 0
            let energy = 0
            for (let i = 0; i < overlap; i += stride) {
              const x = input[offset + i]
              dot += reference[out + i] * x
              energy += x * x
            }
            const similarity = 2 * dot / (power + energy)
            const weighted = similarity - 0.12 * ((offset - center) / radius) ** 2
            if (weighted > score) { best = offset; score = weighted }
          }
        }
        search(low, high, stride)
        if (stride > 1) search(Math.max(low, best - stride), Math.min(high, best + stride), 1)
      }
    }
    for (let ch = 0; ch < channels.length; ch++) {
      const input = channels[ch]
      const output = result[ch]
      const blend = out === 0 ? 0 : Math.min(overlap, count)
      for (let i = 0; i < blend; i++) {
        output[out + i] += fade[i] * (input[best + i] - output[out + i])
      }
      output.set(input.subarray(best + blend, best + count), out + blend)
    }
    if (out + count >= target) break
  }
  return result
}
