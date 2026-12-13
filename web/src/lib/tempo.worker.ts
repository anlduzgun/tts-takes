import { stretchSpeech } from './stretch'

self.onmessage = ({ data }: MessageEvent<{ channels: Float32Array[]; sampleRate: number; rate: number }>) => {
  const output = stretchSpeech(data.channels, data.sampleRate, data.rate)
  self.postMessage(output, { transfer: output.map((channel) => channel.buffer) })
}
