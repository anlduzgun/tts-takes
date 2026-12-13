import { FileText, Plus, Trophy } from 'lucide-react'
import { Button } from '@/components/ui'

export type AddableCellKind = 'synth' | 'markdown' | 'compare'

export function AddCellDivider({ onAdd, disabled }: { onAdd: (kind: AddableCellKind) => void; disabled: boolean }) {
  return (
    <div className="flex flex-wrap items-center justify-center gap-2 py-3" role="group" aria-label="Insert below this cell">
      <div className="hidden sm:block flex-1 border-t" />
      <Button disabled={disabled} onClick={() => onAdd('synth')} title="Insert an empty synthesis cell below with the same voices">
        <Plus size={15} /> Add synthesis cell
      </Button>
      <Button disabled={disabled} onClick={() => onAdd('markdown')} variant="ghost" title="Add a note about direction or pacing">
        <FileText size={14} /> Note cell
      </Button>
      <Button disabled={disabled} onClick={() => onAdd('compare')} variant="ghost" title="Compare shuffled takes without seeing the voices">
        <Trophy size={14} /> Blind arena
      </Button>
      <div className="hidden sm:block flex-1 border-t" />
    </div>
  )
}
