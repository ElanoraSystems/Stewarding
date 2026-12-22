import { Badge } from '@/components/ui/badge'
import { fmtDateTime } from '@/lib/format'
import { amountText } from '@/lib/units'
import { STATUS_LABEL, STATUS_TONE, type Lot } from '@/pages/trace/types'

const STORAGE_TONE: Record<string, string> = { frozen: 'bg-blue-100 text-blue-800', thawed: 'bg-amber-100 text-amber-800' }

/** One received lot or portion lot as a card: what it is, how it is stored, how much is left and anything that needs action. Tapping it opens the lot window. */
export function LotCard({ lot, onOpen }: { lot: Lot; onOpen: (id: number) => void }) {
  const b = lot.balance
  const soon = lot.status === 'active' && !lot.past_use_by && !!lot.use_by && new Date(lot.use_by).getTime() - Date.now() < 48 * 3600000
  return (
    <button type="button" onClick={() => onOpen(lot.id)} aria-label={`Open lot ${lot.code}, ${lot.item}`}
      className="flex h-full w-full flex-col gap-2 rounded-xl border border-border bg-surface p-4 text-left shadow-sm hover:bg-surface-muted/60">
      <span className="flex items-start justify-between gap-2">
        <span className="min-w-0">
          <span className="block truncate text-base font-semibold">{lot.item}</span>
          <span className="block break-all text-xs text-ink-muted">{lot.code}{lot.kind === 'portion' ? ' - portions' : ''}</span>
        </span>
        {lot.status !== 'active' && <Badge tone={STATUS_TONE[lot.status]}>{STATUS_LABEL[lot.status]}</Badge>}
      </span>
      <span className="flex flex-wrap items-center gap-1.5">
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${STORAGE_TONE[lot.condition] ?? 'bg-surface-muted text-ink-muted'}`}>{lot.condition_label}</span>
        {lot.past_use_by && lot.status === 'active' && <Badge tone="critical">Past use-by</Badge>}
        {soon && <Badge tone="warn">Use-by soon</Badge>}
        {lot.refrozen && <Badge tone="warn">Possible refreeze</Badge>}
        {lot.kind === 'received' && lot.condition === 'thawed' && !!lot.thawed_at && <Badge tone="warn">Defrosted</Badge>}
        {!!lot.packs_used && lot.pack_count ? <Badge tone={lot.packs_left ? 'warn' : undefined}>{lot.packs_left} of {lot.pack_count} packs left</Badge> : null}
      </span>
      <span className="mt-auto space-y-0.5 text-xs text-ink-muted">
        {lot.mixed_from?.length ? <span className="block font-medium text-brand-deep">A mix of {lot.mixed_from.join(', ')}</span>
          : !!lot.from_codes?.length && <span className="block font-medium text-brand-deep">Cut from {lot.from_codes.join(', ')}</span>}
        {b ? (
          <>
            <span className="block">{amountText(b.qty, b.unit)} in all: {amountText(b.portioned, b.unit)} in portions{b.waste > 0 ? `, ${amountText(b.waste, b.unit)} waste` : ''}</span>
            <span className={`block font-medium ${b.left <= 0 ? 'text-danger' : 'text-ink'}`}>{amountText(Math.max(b.left, 0), b.unit)} left</span>
          </>
        ) : lot.qty !== null && <span className="block">{amountText(lot.qty, lot.unit ?? '')}{lot.pack_description ? ` (${lot.pack_count} x ${lot.pack_description})` : ''}</span>}
        <span className="block">Use by {lot.use_by ? fmtDateTime(lot.use_by) : '-'}</span>
        <span className="block truncate">{lot.supplier ? `${lot.supplier}, ` : ''}{lot.kind === 'portion' ? 'Portioned' : 'Received'} {fmtDateTime(lot.created_at)}</span>
      </span>
    </button>
  )
}
