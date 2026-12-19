import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { SectionTabs } from '@/components/SectionTabs'
import { useAuth } from '@/lib/auth'
import { useApi } from '@/lib/useApi'
import { FoodItemsTab } from '@/pages/trace/FoodItemsTab'
import { DefrostedTab } from '@/pages/trace/DefrostedTab'
import { TodayTab } from '@/pages/trace/TodayTab'
import { LotsTab } from '@/pages/trace/LotsTab'
import { PortionNamesTab } from '@/pages/trace/PortionNamesTab'
import { RecallTab } from '@/pages/trace/RecallTab'
import { PrintersTab } from '@/pages/trace/PrintersTab'
import { ReceiveLotForm } from '@/pages/trace/ReceiveLotForm'
import { ManualLabelForm } from '@/pages/trace/ManualLabelForm'
import { MixForm } from '@/pages/trace/MixForm'
import { RulesTab } from '@/pages/trace/RulesTab'
import { SplitLotForm } from '@/pages/trace/SplitLotForm'

const TABS = [
  ['today', 'Today', 'lot.view'],
  ['lots', 'Lots', 'lot.view'],
  ['defrosted', 'Defrosting and defrosted', 'lot.view'],
  ['recall', 'Recall trace', 'lot.view'],
  ['receive', 'Receive food', 'lot.receive'],
  ['split', 'Split a lot', 'lot.split'],
  ['manual', 'Manual label', 'lot.view'],
  ['mix', 'Make a mix', 'lot.split'],
  ['rules', 'Shelf life', 'lot.view'],
  ['items', 'Food items', 'lot.manage'],
  ['portions', 'Portion names', 'lot.manage'],
  ['printers', 'Label printers', 'lot.manage'],
] as const

type Tab = (typeof TABS)[number][0]

const GROUPS: { title: string; keys: Tab[] }[] = [
  { title: 'Lots', keys: ['today', 'lots', 'defrosted', 'recall', 'receive', 'split', 'mix', 'manual'] },
  { title: 'Setup', keys: ['rules', 'items', 'portions', 'printers'] },
]

export function TraceabilityPage() {
  const { me } = useAuth()
  const [params, setParams] = useSearchParams()
  const [version, setVersion] = useState(0)
  const manual = useApi<{ locked: boolean }>('/lots/manual-label-access').data
  const allowed = TABS.filter(([key, , permission]) => me?.permissions.includes(permission) && !(key === 'manual' && manual?.locked))  // a manager can lock the Manual label for butchers in Settings
  const requested = params.get('tab') === 'portioned' ? 'lots' : params.get('tab')  // old links to the Portioned tab open the combined list
  const tab: Tab = (allowed.find(([key]) => key === requested) ?? allowed[0])?.[0] ?? 'today'
  const refresh = () => setVersion((v) => v + 1)
  const groups = GROUPS
    .map((g) => ({ title: g.title, items: allowed.filter(([key]) => g.keys.includes(key)).map(([key, label]) => ({ key, label })) }))
    .filter((g) => g.items.length > 0)

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Food Traceability</h1>
      <SectionTabs label="Traceability" groups={groups} active={tab} onSelect={(key) => setParams({ tab: key })} />
      {tab === 'today' && <TodayTab key={`today-${version}`} />}
      {tab === 'lots' && <LotsTab key={`lots-${version}-${params.get("filter")}-${params.get("kind")}-${params.get("tab")}`} kind={params.get('tab') === 'portioned' ? 'portion' : 'all'} />}
      {tab === 'defrosted' && <DefrostedTab key={`defrosted-${version}`} />}
      {tab === 'recall' && <RecallTab initialCode={params.get('lot') ?? ''} />}
      {tab === 'receive' && <ReceiveLotForm onSaved={refresh} />}
      {tab === 'split' && <SplitLotForm key={params.get('lot_id') ?? 'none'} onSaved={refresh} initialLot={Number(params.get('lot_id')) ? { id: Number(params.get('lot_id')), code: params.get('lot') ?? '' } : undefined} />}
      {tab === 'manual' && <ManualLabelForm />}
      {tab === 'mix' && <MixForm onSaved={refresh} />}
      {tab === 'rules' && <RulesTab />}
      {tab === 'items' && <FoodItemsTab />}
      {tab === 'portions' && <PortionNamesTab />}
      {tab === 'printers' && <PrintersTab />}
    </div>
  )
}
