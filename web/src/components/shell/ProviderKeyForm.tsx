import React, { useEffect, useState } from 'react'
import { ExternalLink, KeyRound } from 'lucide-react'
import { api } from '@/lib/api'
import type { HubEngine, ProviderAuthStatus } from '@/types'
import { Button, Input, cn } from '@/components/ui'

/** DOM id of the Gemini key input; `tts:focus-gemini-key` scrolls to and focuses it. */
export const GEMINI_KEY_INPUT_ID = 'tt-gemini-key'

export function focusGeminiKeyInput(): boolean {
  const el = document.getElementById(GEMINI_KEY_INPUT_ID) as HTMLInputElement | null
  if (!el) return false
  el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  window.setTimeout(() => el.focus({ preventScroll: true }), 250)
  return true
}

interface Props {
  engine: HubEngine
  onSaved: (status: ProviderAuthStatus) => void
  onError: (msg: string) => void
  inputId?: string
  autoFocus?: boolean
  className?: string
}

/**
 * Inline API key entry for a cloud provider. The consent checkbox starts
 * UNTICKED unless the user consented before; saving requires it.
 */
export function ProviderKeyForm({ engine, onSaved, onError, inputId, autoFocus, className }: Props) {
  const [key, setKey] = useState('')
  const [consent, setConsent] = useState<boolean>(Boolean(engine.auth_status?.consent))
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (engine.auth_status?.consent) setConsent(true)
  }, [engine.auth_status?.consent])

  const configured = Boolean(engine.auth_status?.configured)
  const canSave = key.trim().length > 0 && consent && !busy

  const save = async () => {
    if (!canSave) return
    setBusy(true)
    try {
      const res = await api.saveProviderSecret(engine.name, key.trim(), consent)
      setKey('')
      onSaved(res.status)
    } catch (e) {
      onError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={cn('space-y-2', className)}>
      <div className="flex gap-2">
        <div className="relative flex-1">
          <KeyRound className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--fg-faint)]" />
          <Input
            id={inputId}
            type="password"
            autoComplete="off"
            spellCheck={false}
            autoFocus={autoFocus}
            placeholder={configured ? 'Paste a new key to replace…' : 'Paste API key (AIza…)'}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void save()
            }}
            className="font-mono pl-8"
          />
        </div>
        <Button
          variant="primary"
          size="sm"
          disabled={!canSave}
          onClick={() => void save()}
          title={!consent ? 'Tick the consent box first' : undefined}
        >
          {busy ? 'Saving…' : 'Save'}
        </Button>
      </div>
      <label className="flex items-start gap-2 text-[11px] leading-snug text-[var(--fg-muted)] cursor-pointer select-none">
        <input
          type="checkbox"
          checked={consent}
          onChange={(e) => setConsent(e.target.checked)}
          className="mt-0.5 accent-[var(--accent)]"
        />
        <span>
          I agree that text I synthesize with {engine.title} is sent to the provider.
          {engine.auth?.privacy_notice ? ` ${engine.auth.privacy_notice}` : ''} The key is stored in the macOS Keychain,
          never in project folders.
        </span>
      </label>
      {engine.auth?.key_url && (
        <a
          href={engine.auth.key_url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 text-[11px] text-[var(--cloud)] hover:underline"
        >
          {engine.name.includes('gemini') ? 'Get a key in Google AI Studio' : 'Get an API key'} <ExternalLink className="w-3 h-3" />
        </a>
      )}
    </div>
  )
}
