import { FileText, Plus, Trophy } from 'lucide-react'
import { Button } from '@/components/ui'

export type AddableCellKind = 'synth' | 'markdown' | 'compare'

export function AddCellDivider({ onAdd, disabled }: { onAdd: (kind: AddableCellKind) => void; disabled: boolean }) {
  return (
    <div className="flex flex-wrap items-center justify-center gap-1 py-3" role="group" aria-label="Insert below this cell">
      <div className="hidden sm:block flex-1 border-t" />
      <Button disabled={disabled} variant="ghost" aria-label="Add synthesis cell" onClick={() => onAdd('synth')} title="Insert an empty synthesis cell below with the same voices">
        <Plus size={15} /> Add cell
      </Button>
      <Button disabled={disabled} onClick={() => onAdd('markdown')} variant="ghost" aria-label="Note cell" title="Note cell · Write a direction or idea">
        <FileText size={15} />
      </Button>
      <Button disabled={disabled} onClick={() => onAdd('compare')} variant="ghost" aria-label="Blind arena" title="Blind arena · Compare shuffled takes">
        <Trophy size={15} />
      </Button>
      <div className="hidden sm:block flex-1 border-t" />
    </div>
  )
}
