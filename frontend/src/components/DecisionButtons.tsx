import { Button } from '@/components/ui/button'

interface Props {
  onApprove: () => void
  onReject: () => void
  approveLabel?: string
  rejectLabel?: string
  disabled?: boolean
  /** For a table row: the smaller button size, still with the gap. */
  compact?: boolean
}

/** Approve and Reject side by side: full-size buttons with a clear gap so a tap on a phone cannot land on the wrong one, and Reject in its own warning colour. */
export function DecisionButtons({ onApprove, onReject, approveLabel = 'Approve', rejectLabel = 'Reject', disabled, compact }: Props) {
  return (
    <span className="inline-flex flex-wrap items-center gap-3">
      <Button size={compact ? 'sm' : 'default'} className="min-w-24" disabled={disabled} onClick={onApprove}>{approveLabel}</Button>
      <Button size={compact ? 'sm' : 'default'} variant="outline" className="min-w-24 border-danger/40 text-danger hover:bg-danger-soft" disabled={disabled} onClick={onReject}>{rejectLabel}</Button>
    </span>
  )
}
