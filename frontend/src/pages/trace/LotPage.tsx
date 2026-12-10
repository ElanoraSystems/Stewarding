import { ArrowLeft } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { LotDetail } from '@/pages/trace/LotDetail'

/** One lot on its own page, so it can be linked, scanned to and used on a phone; other lots in its family open the same way. */
export function LotPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const lotId = Number(id)
  return (
    <div className="space-y-4">
      <Button type="button" variant="outline" onClick={() => (window.history.length > 1 ? navigate(-1) : navigate('/traceability?tab=lots'))}><ArrowLeft className="mr-2 h-4 w-4" aria-hidden />Back to lots</Button>
      {Number.isFinite(lotId) && <LotDetail key={lotId} id={lotId} onOpen={(next) => navigate(`/traceability/lot/${next}`)} />}
    </div>
  )
}
