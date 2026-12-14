import type { HubEngine, RefClip } from '../types'
import { isEngineReady } from './engineState.ts'

export interface VoiceChoice {
  value: string
  label: string
  group: string
  hint?: string
  setting: 'voice' | 'ref'
}

/** The built-in voice has an empty selector value, stored as a null reference. */
export function voiceChoices(engine: HubEngine, refs: RefClip[], engines: HubEngine[]): VoiceChoice[] {
  if (engine.controls?.ref?.kind !== 'ref') {
    return engine.voices.map(value => ({
      value, label: value, group: '', hint: engine.voice_meta?.[value], setting: 'voice',
    }))
  }
  const choices: VoiceChoice[] = [
    { value: '', label: 'Built-in voice', group: '', setting: 'ref' },
    ...refs.map(r => ({
      value: r.rel, label: r.name, group: r.source === 'kokoro' ? 'Saved references' : 'Project recordings',
      hint: r.rel, setting: 'ref' as const,
    })),
  ]
  // resolve_ref supports kokoro:VOICE. Only offer names the backend can resolve.
  const source = engines.find(e => e.name === 'kokoro' && e.capabilities.reference_from && isEngineReady(e))
  if (source) {
    const saved = new Set(refs.map(r => r.rel.replace(/@1(?:\.0+)?$/, '')))
    for (const name of source.voices) {
      const value = 'kokoro:' + name
      if (!/^[a-z]{2}_[a-z]+$/.test(name) || saved.has(value)) continue
      choices.push({ value, label: name, group: 'Kokoro references', hint: source.voice_meta?.[name], setting: 'ref' })
    }
  }
  return choices
}

export function voiceSettings(settings: Record<string, unknown>, choice: VoiceChoice) {
  return { ...settings, [choice.setting]: choice.value || null }
}

export function voiceLabel(engine: string, settings: Record<string, unknown>) {
  const name = settings.voice || settings.ref
  return name ? engine + ' · ' + String(name).split('/').pop() : engine
}
