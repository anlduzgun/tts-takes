import { ArrowRight, Cloud, Cpu } from 'lucide-react'
import { Button, Card } from '@/components/ui'

export function Onboarding({ onOpenHub }: { onOpenHub: () => void }) {
  return (
    <Card className="flex flex-wrap items-center justify-between gap-4 p-5">
      <div className="space-y-2 text-xs text-[var(--fg-muted)]">
        <h2 className="text-sm font-semibold text-[var(--fg)]">Choose a voice engine to start</h2>
        <p className="flex items-center gap-2"><Cpu size={15} className="text-[var(--local)]" /> Local engines keep your text and audio on this Mac.</p>
        <p className="flex items-center gap-2"><Cloud size={15} className="text-[var(--cloud)]" /> Cloud providers use your API key and require your consent.</p>
      </div>
      <Button variant="primary" onClick={onOpenHub}>Open Model Hub <ArrowRight size={14} /></Button>
    </Card>
  )
}
