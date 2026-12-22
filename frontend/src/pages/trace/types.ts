import type { Balance } from '@/lib/units'

export interface Lot {
  id: number
  code: string
  kind: 'received' | 'portion'
  item: string
  food_item_id: number
  food_group: string
  group_label: string
  condition: string
  condition_label: string
  supplier: string | null
  supplier_id?: number | null
  supplier_lot: string | null
  produced_on: string | null
  expiry_on: string | null
  use_by: string | null
  past_use_by: boolean
  refrozen?: boolean
  vacuum_packed?: boolean
  use_by_limited?: boolean
  portion_count?: number
  marinated?: boolean
  defrost_method?: string | null
  defrosted_parts?: number
  temp_c: number | null
  qty: number | null
  waste_qty: number | null
  unit: string | null
  pack_count: number | null
  packs_used?: number
  packs_left?: number | null
  pack_description: string | null
  tag_number: string | null
  origin: string | null
  location_id: number
  location: string | null
  status: Status
  note: string | null
  created_by_name: string | null
  created_at: string
  thawed_at: string | null
  children?: Lot[]
  mixed_from?: string[] | null
  from_codes?: string[]  // the lot(s) this one was cut from or made from
  balance?: Balance | null
}

export type Status = 'active' | 'used_up' | 'discarded' | 'on_hold'

export interface Use {
  reading_id: number
  lot_id: number
  lot_code: string
  at: string
  equipment: string
  stage: string
  display: string
  passed: boolean
  by: string | null
  rejected: boolean
}

export interface TimelineItem {
  at: string
  kind: string
  title: string
  detail: string
  lot_code: string
  by: string | null
  tone: 'neutral' | 'ok' | 'critical'
  folded?: boolean
}

export interface Trace {
  family?: { root_id: number; roots?: number[]; lots: Lot[]; links: [number, number][]; amounts?: { parent: number; child: number; qty: number; unit: string | null }[] }
  lot: Lot
  can_edit: boolean
  edit_blocked: string | null
  portion_edit_blocked?: string | null
  undo_defrost_blocked?: string | null
  undo_defrost_part?: boolean
  undo_cut_blocked?: string | null
  mix_sources?: { lot_id: number; code: string; qty: number; unit: string | null }[] | null
  undo_mix_blocked?: string | null
  delivery_locked?: boolean
  refreeze_blocked?: string | null
  defrost?: { limits: { in_min: number; in_max: number; out_min: number; out_max: number }; finished_at: string | null; count?: number }
  balance: Balance | null
  timeline: TimelineItem[]
  back: Lot[]
  forward: Lot[]
  uses_back: Use[]
  uses_forward: Use[]
  events: { kind: string; detail: string; by: string | null; at: string }[]
}

export interface Rules {
  groups: { key: string; label: string }[]
  conditions: { key: string; label: string }[]
  rules: { id: number; food_group: string; condition: string; hours: number; note: string | null }[]
  cold_chain: Record<string, number>
}

export const STATUS_LABEL: Record<Status, string> = { active: 'Active', used_up: 'Used up', discarded: 'Discarded', on_hold: 'On hold' }
export const STATUS_TONE: Record<Status, 'ok' | 'neutral' | 'critical' | 'warn'> = { active: 'ok', used_up: 'neutral', discarded: 'critical', on_hold: 'warn' }
export const RECEIVED_CONDITIONS = [['chilled_raw', 'Chilled, raw'], ['vacuum_chilled', 'Vacuum packed, chilled'], ['frozen', 'Frozen']] as const
