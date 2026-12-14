import React, { useEffect, useState } from 'react'
import { ExternalLink, KeyRound } from 'lucide-react'
import { api } from '@/lib/api'
import type { HubEngine, ProviderAuthStatus } from '@/types'
import { Button, Input, cn } from '@/components/ui'

interface Props {
  engine: HubEngine
  onSaved: (status: ProviderAuthStatus) => void
  onError: (msg: string) => void
  autoFocus?: boolean
  className?: string
}

/**
 * Inline API key entry for a cloud provider. The consent checkbox starts
 * UNTICKED unless the user consented before; saving requires it.
 */
export function ProviderKeyForm({ engine, onSaved, onError, autoFocus, className }: Props) {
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
            aria-label={`API key for ${engine.title}`}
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
          {engine.auth?.privacy_notice || `Text is sent to ${engine.title} for synthesis.`} I agree to this use.
        </span>
      </label>
      <p className="text-[11px] text-[var(--fg-muted)]">
        {engine.auth_status?.preferred_storage === 'keychain'
          ? 'Saved outside your projects in Keychain, with a private local file as fallback.'
          : 'Saved outside your projects in a plain-text file with owner-only permissions.'}
      </p>
      {engine.auth?.key_url && (
        <a
          href={engine.auth.key_url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 text-[11px] text-[var(--cloud)] hover:underline"
        >
          Get an API key <ExternalLink className="w-3 h-3" />
        </a>
      )}
    </div>
  )
}
