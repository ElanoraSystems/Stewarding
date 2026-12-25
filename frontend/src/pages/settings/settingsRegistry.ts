export type RulesSection = 'attendance' | 'monitoring-rules' | 'qr-codes' | 'approvals' | 'breakage' | 'receiving' | 'location'

export interface SettingDef {
  key: string
  section: RulesSection
  kind: 'toggle' | 'number'
  label: string
  unit?: string
}

export const SECTION_TITLES: Record<RulesSection, string> = {
  attendance: 'Check-in and attendance rules',
  'monitoring-rules': 'Monitoring rules',
  'qr-codes': 'QR codes',
  approvals: 'Approvals and escalation',
  breakage: 'Breakage approval',
  receiving: 'Receiving',
  location: 'Location check (GPS)',
}

export const SETTINGS: SettingDef[] = [
  { key: 'attendance.face_required', section: 'attendance', kind: 'toggle', label: 'Require face verification to check in and out' },
  { key: 'attendance.face_liveness', section: 'attendance', kind: 'toggle', label: 'Live head-turn check, with a snapshot kept' },
  { key: 'attendance.by_location', section: 'attendance', kind: 'toggle', label: 'Staff choose a location to check in, and attendance is shown by location' },
  { key: 'attendance.missed_checkout_after_shift_hours', section: 'attendance', kind: 'number', label: 'Not checked out: alert this long after the shift ends', unit: 'hours' },
  { key: 'attendance.missed_checkout_hours', section: 'attendance', kind: 'number', label: 'Missed check-out after (only when there is no shift)', unit: 'hours' },
  { key: 'attendance.punchout_review', section: 'attendance', kind: 'toggle', label: 'List check-ins nobody closed under Leave, so a manager can change them to absent, sick leave or week off' },
  { key: 'attendance.max_accuracy_m', section: 'attendance', kind: 'number', label: 'Largest location error accepted', unit: 'metres' },
  { key: 'attendance.infer_shift_minutes', section: 'attendance', kind: 'number', label: 'Someone nobody rostered is put on the shift starting within this long of their check-in (0 = never)', unit: 'minutes' },
  { key: 'attendance.snapshot_days', section: 'attendance', kind: 'number', label: 'Keep face snapshots for (0 = keep them)', unit: 'days' },
  { key: 'attendance.face_match_max', section: 'attendance', kind: 'number', label: 'Face match limit (lower is stricter)', unit: '10 to 80' },

  { key: 'temp.due_grace_minutes', section: 'monitoring-rules', kind: 'number', label: 'Grace period for a due check', unit: 'minutes' },
  { key: 'temp.retest_minutes', section: 'monitoring-rules', kind: 'number', label: 'Retest due after corrective action', unit: 'minutes' },
  { key: 'temp.escalate_after_minutes', section: 'monitoring-rules', kind: 'number', label: 'Escalate an unresolved failed check after', unit: 'minutes' },
  { key: 'temp.pending_alert_hours', section: 'monitoring-rules', kind: 'number', label: 'Warn when a time out is missing after (0 = never)', unit: 'hours' },
  { key: 'temp.repeat_failure_count', section: 'monitoring-rules', kind: 'number', label: 'Repeat-failure alert at', unit: 'failures' },
  { key: 'temp.repeat_failure_days', section: 'monitoring-rules', kind: 'number', label: 'Repeat-failure window', unit: 'days' },

  { key: 'docs.warn_days', section: 'monitoring-rules', kind: 'number', label: 'Warn this long before a certificate expires', unit: 'days' },
  { key: 'health.clear_hours', section: 'monitoring-rules', kind: 'number', label: 'Someone excluded for illness may return after being symptom-free for', unit: 'hours' },
  { key: 'hygiene.digital_signoff', section: 'monitoring-rules', kind: 'toggle', label: 'Sign hygiene checks digitally: the checker is recorded from their login and the employee acknowledges or disputes on their own screen (off: both draw a signature)' },
  { key: 'hygiene.due_weekday', section: 'monitoring-rules', kind: 'number', label: 'Remind about the weekly hygiene checks still to do from this day', unit: '0 Monday to 6 Sunday' },
  { key: 'allergen.review_days', section: 'monitoring-rules', kind: 'number', label: 'A dish\'s allergens must be checked again after', unit: 'days' },
  { key: 'calibration.require_probe', section: 'monitoring-rules', kind: 'toggle', label: 'A check made with a thermometer must name the probe used' },
  { key: 'calibration.interval_days', section: 'monitoring-rules', kind: 'number', label: 'A probe must be calibrated again after', unit: 'days' },
  { key: 'scan.monitoring_required', section: 'qr-codes', kind: 'toggle', label: 'Scan the location QR code (or the monitoring point\'s own) to record monitoring checks' },
  { key: 'scan.checklists_required', section: 'qr-codes', kind: 'toggle', label: 'Scan the QR code of the location to complete its checklist tasks' },
  { key: 'scan.valid_minutes', section: 'qr-codes', kind: 'number', label: 'A scan stays valid for', unit: 'minutes' },

  { key: 'approval.checklists', section: 'approvals', kind: 'toggle', label: 'Every completed checklist task needs approval' },
  { key: 'rush.tasks', section: 'approvals', kind: 'number', label: 'Flag tasks ticked in a burst when one person ticks this many (0 turns the flag off)', unit: 'tasks' },
  { key: 'rush.minutes', section: 'approvals', kind: 'number', label: '... within this long', unit: 'minutes' },
  { key: 'reminder.lead_minutes', section: 'approvals', kind: 'number', label: 'Reminder before a deadline', unit: 'minutes' },
  { key: 'escalation.supervisor_after_minutes', section: 'approvals', kind: 'number', label: 'Escalate to supervisor after', unit: 'minutes overdue' },
  { key: 'checklist.grace_minutes', section: 'approvals', kind: 'number', label: 'Grace period before a task counts as overdue', unit: 'minutes' },
  { key: 'checklist.day_end_hour', section: 'approvals', kind: 'number', label: 'A task with no time and no shift is due at this hour the next morning (0 for 23:59 the same day)', unit: 'o\'clock' },
  { key: 'checklist.open_before_minutes', section: 'approvals', kind: 'number', label: 'A task with a deadline time opens this long before it (0 for any time that day)', unit: 'minutes' },
  { key: 'checklist.alert_priority', section: 'approvals', kind: 'number', label: 'Overdue alerts: 0 every task, 1 high and critical only, 2 critical only', unit: '0 to 2' },
  { key: 'checklist.notify_completed', section: 'approvals', kind: 'toggle', label: 'Tell supervisors and managers when a whole checklist is completed and needs no approval (approvers always get one message when a checklist that needs approval is complete)' },
  { key: 'escalation.manager_after_minutes', section: 'approvals', kind: 'number', label: 'Escalate to manager after', unit: 'minutes overdue' },

  { key: 'breakage.approval_qty', section: 'breakage', kind: 'number', label: 'Approval needed from this quantity', unit: 'units' },
  { key: 'breakage.approval_cost', section: 'breakage', kind: 'number', label: 'Approval needed from this estimated cost' },

  { key: 'stock.lock_through', section: 'receiving', kind: 'number', label: 'Lock stock figures up to this month (0 = no lock)', unit: 'YYYYMM, such as 202609' },
  { key: 'stock.round_tolerance_units', section: 'receiving', kind: 'number', label: 'Count rounds: normal counting error, at least', unit: 'units' },
  { key: 'stock.round_tolerance_percent', section: 'receiving', kind: 'number', label: 'Count rounds: or this share of the books if larger', unit: '%' },
  { key: 'geofence.attendance', section: 'location', kind: 'toggle', label: 'Check-in and check-out only inside the work area' },
  { key: 'geofence.monitoring', section: 'location', kind: 'toggle', label: 'Monitoring logs only inside the work area' },
  { key: 'geofence.checklists', section: 'location', kind: 'toggle', label: 'Checklist tasks only inside the work area' },
  { key: 'receiving.allow_old_invoices', section: 'receiving', kind: 'toggle', label: 'Allow receiving against invoices older than two years' },
  { key: 'lots.lock_delivery_for_butchers', section: 'receiving', kind: 'toggle', label: 'Lock received deliveries for butchers: only a manager can correct a delivery (butchers can still defrost, portion, freeze again and undo)' },
  { key: 'lots.lock_manual_label_for_butchers', section: 'receiving', kind: 'toggle', label: 'Lock the Manual label for butchers: only people who are not butchers can print a hand-typed label' },
  { key: 'defrost.max_hours', section: 'monitoring-rules', kind: 'number', label: 'Longest a defrost may run without its time out (the lot cannot be used after this; only a manager can record a later time out; 0 = no limit)', unit: 'hours' },
  { key: 'labels.show_qr', section: 'receiving', kind: 'toggle', label: 'Print the QR code on lot labels (turn off to print without it: larger text and lot code; the lot code at the bottom is typed into the app instead)' },
]
