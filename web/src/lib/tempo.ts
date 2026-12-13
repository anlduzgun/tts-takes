/** Make a short-lived, local listening copy. Never detach the original AudioBuffer. */
export function renderTempo(ctx: AudioContext, source: AudioBuffer, rate: number): Promise<AudioBuffer> {
  if (rate === 1) return Promise.resolve(source)
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./tempo.worker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = ({ data }: MessageEvent<Float32Array<ArrayBuffer>[]>) => {
      worker.terminate()
      try {
        const output = ctx.createBuffer(data.length, data[0].length, source.sampleRate)
        data.forEach((samples, ch) => output.copyToChannel(samples, ch))
        resolve(output)
      } catch (error) {
        reject(error)
      }
    }
    worker.onerror = (error) => {
      worker.terminate()
      reject(error)
    }
    const channels = Array.from({ length: source.numberOfChannels }, (_, i) => source.getChannelData(i).slice())
    worker.postMessage({ channels, sampleRate: source.sampleRate, rate }, channels.map((c) => c.buffer))
  })
}
