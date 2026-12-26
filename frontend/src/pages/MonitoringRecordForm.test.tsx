import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { MonitoringRecordForm, type EquipmentItem } from '@/pages/MonitoringRecordForm'

const mocks = vi.hoisted(() => ({ api: vi.fn(async (_path: string, _options?: unknown) => ({}) as unknown), geofence: false }))

vi.mock('@/lib/api', () => ({ api: mocks.api, uploadFile: vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ me: { geofence_monitoring: mocks.geofence } }) }))
vi.mock('@/lib/geo', () => ({ currentPosition: async () => ({ latitude: 29.376, longitude: 47.9775, accuracy: 12 }) }))
vi.mock('@/lib/toast', () => ({ useRun: () => async (action: () => Promise<unknown>) => { await action(); return true } }))
vi.mock('@/lib/useLookups', () => ({ useLookup: () => [] }))

const check = (id: number, stage: string, time: string | null, timing = time ? 'checkpoint' : 'manual') => ({
  id, stage, parameter: 'Temperature', unit: '°C', value_type: 'number', options: null, fail_options: null, max_length: null, require_reference: false, required: true,
  reference_label: null, phase: null, source: 'independent_probe', timing, min_value: 0, max_value: 5, time_of_day: time, interval_minutes: null,
  weekdays: [], day_of_month: null, active: true,
})

const chiller = (checks: ReturnType<typeof check>[]) => ({ id: 1, code: 'CH-1', name: 'Chiller #25', kind: 'Cold storage', location_id: 1, status: 'operational', active: true, supervisor_id: null,
  procedure_reference: null, maintenance_notes: null, visible_to: null, schedules: checks, needs_attention: false, recent_failures: 0 }) as unknown as EquipmentItem

describe('MonitoringRecordForm check choice', () => {
  it('records the check that is due now and gives no drop-down to pick the other time by mistake', async () => {
    render(<MonitoringRecordForm equipment={[chiller([check(1, 'morning_temperature', '08:00:00'), check(2, 'afternoon_temperature', '16:00:00')])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await userEvent.setup().selectOptions(screen.getByLabelText('Monitoring point'), '1')
    expect(screen.queryByRole('combobox', { name: 'Check' })).toBeNull()
    expect(screen.getByText('Afternoon temperature at 16:00')).toBeTruthy()
    expect(screen.getByText(/Also waiting: Morning temperature at 08:00/)).toBeTruthy()
  })

  it('keeps the drop-down for checks that have no time of day, which the clock cannot tell apart', async () => {
    render(<MonitoringRecordForm equipment={[chiller([check(1, 'probe_check', null, 'manual'), check(2, 'door_check', null, 'startup')])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await userEvent.setup().selectOptions(screen.getByLabelText('Monitoring point'), '1')
    expect(screen.getByRole('combobox', { name: 'Check' })).toBeTruthy()
  })

  it('sends where the check was recorded when the organization has a work area, and not when it has none', async () => {
    const user = userEvent.setup()
    for (const geofence of [true, false]) {
      mocks.api.mockClear()
      mocks.geofence = geofence
      const { unmount } = render(<MonitoringRecordForm equipment={[chiller([check(1, 'morning_temperature', '08:00:00')])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
      await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
      await user.type(screen.getByLabelText('Temperature'), '3')
      await user.click(screen.getByRole('button', { name: 'Record check' }))
      const body = (mocks.api.mock.calls.find((c) => c[0] === '/monitoring/readings/batch') as unknown as [string, { body: Record<string, unknown> }])[1].body  // the first call is the list of thermometers
      expect(body.latitude).toBe(geofence ? 29.376 : undefined)
      unmount()
    }
  })

  it('lets each item of a time in choose how long it takes before its time out is due', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    const timeIn = { ...check(1, 'time_in', null, 'manual'), phase: 'start', max_open_minutes: 1440, min_value: -40, max_value: -18 }
    render(<MonitoringRecordForm equipment={[chiller([timeIn as unknown as ReturnType<typeof check>])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '20')
    expect(screen.getByRole('option', { name: 'Standard: 24 hours' })).toBeTruthy()
    await user.selectOptions(screen.getByLabelText(/Ready after/), '48')
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { readings: { ready_after_minutes: number }[] } }]
    expect(call[1].body.readings[0].ready_after_minutes).toBe(48 * 60)
  })

  it('lets a defrosting entry be given the time it was really done', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    const timeIn = { ...check(1, 'time_in', null, 'manual'), phase: 'start', max_open_minutes: 1440, min_value: -40, max_value: -18 }
    render(<MonitoringRecordForm equipment={[{ ...chiller([timeIn as unknown as ReturnType<typeof check>]), kind: 'Defrosting' }]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '-20')
    expect(screen.queryByText('Ready after (when its time out is due)')).toBeNull()               // no running clock for defrosting
    expect(screen.queryByText('Check')).toBeNull()                                                 // the greyed check name is gone
    const timeField = screen.getByLabelText(/Time in \(date and time\)/) as HTMLInputElement
    expect(timeField.value).toMatch(/^\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}$/)                                       // filled with now, as dd/mm/yyyy
    await user.clear(timeField)
    await user.type(timeField, '02/03/2026 08:00')
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { readings: { recorded_at: string }[] } }]
    expect(call[1].body.readings[0].recorded_at).toContain('2026-03-02')
  })

  it('cooling can have its time out entered with the time in', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/monitoring/readings/batch') ? [{ id: 90 }] : path.startsWith('/monitoring/cooked') || path.startsWith('/lots/search') ? [] : {}))
    const timeIn = { ...check(1, 'time_in', null, 'manual'), stage: 'Time in', phase: 'start', trace_lots: true, min_value: 60, max_value: 100 }
    const out = { ...check(2, 'cooled', null, 'manual'), stage: 'Cooled to 4 °C or below', phase: 'finish', min_value: -5, max_value: 4 }
    render(<MonitoringRecordForm equipment={[{ ...chiller([timeIn, out] as unknown as ReturnType<typeof check>[]), kind: 'Cooling' }]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '70')
    await user.type(screen.getByLabelText('Lot code or food name'), 'Tomato sauce')
    fireEvent.change(screen.getByLabelText('Time out (date and time)'), { target: { value: '2026-03-02T09:00' } })
    await user.type(screen.getByLabelText('Core temperature at the time out (C)'), '3')
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const sent = mocks.api.mock.calls.filter((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { start_reading_id?: number; readings: { schedule_id: number; value?: number; recorded_at?: string }[] } }][]
    expect(sent).toHaveLength(2)  // the time in, then the time out
    expect(sent[1][1].body.start_reading_id).toBe(90)
    expect(sent[1][1].body.readings[0]).toMatchObject({ schedule_id: 2, value: 3 })
    expect(sent[1][1].body.readings[0].recorded_at).toContain('2026-03-02')
  })

  it('defrosting has one time out with its core temperature and whether it is fully defrosted, sent as one entry', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/monitoring/readings/batch') ? [{ id: 90 }] : path.startsWith('/lots/defrostable') ? { frozen: [{ id: 11, code: 'DL-A', item: 'Chicken', pack: null, packs: null, qty: 10, unit: 'kg', use_by: null, past_use_by: false, location: 'Kitchen', supplier_lot: null, started_at: null, blocked: null }], defrosting: [] } : path.startsWith('/monitoring/batches') || path.startsWith('/lots/search') ? [] : {}))
    const timeIn = { ...check(1, 'time_in', null, 'manual'), stage: 'Time in', phase: 'start', trace_lots: true, min_value: -40, max_value: -18 }
    const full = { ...check(2, 'time_out', null, 'manual'), stage: 'Time out', parameter: 'Fully defrosted', value_type: 'yes_no', phase: 'finish', min_value: null, max_value: null }
    const core = { ...check(3, 'time_out', null, 'manual'), stage: 'Time out', phase: 'finish', min_value: 0, max_value: 5 }
    render(<MonitoringRecordForm equipment={[{ ...chiller([timeIn, full, core] as unknown as ReturnType<typeof check>[]), kind: 'Defrosting' }]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '-20')
    await user.click(await screen.findByRole('button', { name: 'Choose DL-A' }))                    // a frozen lot is tapped, not typed
    expect(screen.getAllByLabelText(/Time out \(date and time\)/)).toHaveLength(1)                 // one date and time, not one for each check
    fireEvent.change(screen.getByLabelText('Time out (date and time)'), { target: { value: '2026-03-02T09:00' } })
    await user.type(screen.getByLabelText('Core temperature at the time out (C)'), '3')
    await user.selectOptions(screen.getByLabelText('Fully defrosted'), '1')
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const sent = mocks.api.mock.calls.filter((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { start_reading_id?: number; readings: { schedule_id: number; value?: number; recorded_at?: string }[] } }][]
    expect(sent).toHaveLength(2)
    expect((sent[0][1].body.readings[0] as unknown as { lot_ids: number[] }).lot_ids).toEqual([11])
    expect(sent[1][1].body.start_reading_id).toBe(90)
    expect(sent[1][1].body.readings.map((r) => [r.schedule_id, r.value])).toEqual([[2, 1], [3, 3]])
    expect(sent[1][1].body.readings.every((r) => r.recorded_at?.includes('2026-03-02'))).toBe(true)
  })

  it('reheating has the temperature after reheating on the same page and no ready-after choice', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/monitoring/readings/batch') ? [{ id: 91 }] : path.startsWith('/monitoring/batches') || path.startsWith('/lots/search') ? [] : {}))
    const out = { ...check(1, 'out_of_fridge', null, 'manual'), stage: 'Out of refrigeration', phase: 'start', trace_lots: true, min_value: -5, max_value: 10 }
    const after = { ...check(2, 'reheated', null, 'manual'), stage: 'Core temperature after reheating', phase: 'finish', min_value: 75, max_value: 120, max_open_minutes: 60 }
    render(<MonitoringRecordForm equipment={[{ ...chiller([out, after] as unknown as ReturnType<typeof check>[]), kind: 'Reheating' }]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    expect(screen.queryByText(/Ready after/)).toBeNull()
    expect(screen.queryByText(/Next step/)).toBeNull()
    await user.type(screen.getByLabelText('Temperature'), '4')
    await user.type(screen.getByLabelText('Lot code or food name'), 'Tomato sauce')
    await user.type(screen.getByLabelText(/Core temperature after reheating/), '78')
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const sent = mocks.api.mock.calls.filter((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { start_reading_id?: number; readings: { schedule_id: number; value?: number }[] } }][]
    expect(sent).toHaveLength(2)
    expect(sent[1][1].body.start_reading_id).toBe(91)
    expect(sent[1][1].body.readings[0]).toMatchObject({ schedule_id: 2, value: 78 })
  })

  it('reheating asks for the time in, and for the time out next to the temperature after reheating', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    const out = { ...check(1, 'out_of_fridge', null, 'manual'), stage: 'Out of refrigeration', phase: 'start', trace_lots: true, min_value: -5, max_value: 10 }
    const after = { ...check(2, 'reheated', null, 'manual'), stage: 'Core temperature after reheating', phase: 'finish', min_value: 75, max_value: 120, max_open_minutes: 60 }
    render(<MonitoringRecordForm equipment={[{ ...chiller([out, after] as unknown as ReturnType<typeof check>[]), kind: 'Reheating' }]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    expect(screen.getByText('Time in (date and time)')).toBeTruthy()
    expect(screen.queryByText('Time out (date and time)')).toBeNull()  // only once a temperature after reheating is typed
    await user.type(screen.getByLabelText(/Core temperature after reheating/), '78')
    expect(screen.getByText('Time out (date and time)')).toBeTruthy()
  })

  it('lists each point with the check that is due, as the Monitoring page does', () => {
    render(<MonitoringRecordForm equipment={[chiller([check(1, 'morning_temperature', '08:00:00'), check(2, 'afternoon_temperature', '16:00:00')])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    expect(screen.getByRole('option', { name: 'Chiller #25 - Afternoon temperature at 16:00 (+1 more)' })).toBeTruthy()
  })

  it('lets a time in name the food in words when it is not a lot in the system', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async (path: string) => {
      if (path.startsWith('/lots/search')) return []
      if (path.startsWith('/lots/by-code')) throw new Error('No such lot')  // so the typed name is kept as words
      return {}
    })
    const timeIn = { ...check(1, 'time_in', null, 'manual'), phase: 'start', trace_lots: true, min_value: -40, max_value: -18 }
    render(<MonitoringRecordForm equipment={[chiller([timeIn as unknown as ReturnType<typeof check>])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '20')
    const submit = screen.getByRole('button', { name: 'Record check' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)  // no lot and no name yet
    expect(screen.getByLabelText('Lot code or food name').closest('label')).toBeNull()  // a label around the picker loses taps on its list on a phone
    await user.type(screen.getByLabelText('Lot code or food name'), 'Chicken thighs')
    expect(submit.disabled).toBe(false)  // the typed name counts as it is typed
    await user.click(screen.getByRole('button', { name: 'Use "Chicken thighs" as the item' }))  // a button, so no one has to know to press Enter
    expect(submit.disabled).toBe(false)
    await user.click(submit)
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { readings: { reference: string; lot_ids: number[] }[] } }]
    expect(call[1].body.readings[0]).toMatchObject({ reference: 'Chicken thighs', lot_ids: [] })
  })

  it('lets reheating pick a dish cooked in the kitchen instead of typing it again, and cooling explains the date it adds', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    const batch = { label: 'Chicken curry · 3 Dec 2026 · #1', reading_id: 77, point: 'Cooling', location_id: 1, cooked_at: '2026-12-03T10:00:00Z', cooled: true, reheated: false }
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/monitoring/batches') ? [batch, { ...batch, label: 'Tomato sauce · 2 Dec 2026 · #1', cooled: false, reheated: true }] : path.startsWith('/lots/search') ? [] : {}))
    const timeIn = { ...check(1, 'out_of_refrigeration', null, 'manual'), phase: 'start', trace_lots: true, min_value: -5, max_value: 10 }
    const reheating = { ...chiller([timeIn as unknown as ReturnType<typeof check>]), kind: 'Reheating' } as unknown as EquipmentItem
    const { unmount } = render(<MonitoringRecordForm equipment={[reheating]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '4')
    await user.click(await screen.findByRole('button', { name: /Chicken curry · 3 Dec 2026 · #1/ }))
    expect(screen.getByText(/Still cooling/)).toBeTruthy()
    expect(screen.getByText(/Reheated already/)).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()  // a cooled batch is linked, so no warning
    await user.type(screen.getByLabelText('Lot code or food name'), 'Chiken curry')
    await user.click(screen.getByRole('button', { name: 'Use "Chiken curry" as the item' }))
    expect(screen.getByRole('alert').textContent).toMatch(/Chiken curry.*does not match any dish cooled.*not be linked/)
    expect((screen.getByRole('button', { name: 'Record check' }) as HTMLButtonElement).disabled).toBe(false)  // a warning, not a block
    await user.click(screen.getByRole('button', { name: /Chicken curry · 3 Dec 2026 · #1/ }))
    expect(screen.queryByRole('alert')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { cooked_from_id: number | null; readings: { reference: string; lot_ids: number[] }[] } }]
    expect(call[1].body.readings[0]).toMatchObject({ reference: 'Chicken curry · 3 Dec 2026 · #1', lot_ids: [] })
    expect(call[1].body.cooked_from_id).toBe(77)  // the tapped batch is joined to its cooling record, not only by its name
    unmount()
    const cooling = { ...chiller([timeIn as unknown as ReturnType<typeof check>]), kind: 'Cooling' } as unknown as EquipmentItem
    render(<MonitoringRecordForm equipment={[cooling]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    expect(screen.getByText(/gets today.s date and a number added/)).toBeTruthy()
  })

  it('lets a cooling time in pick what the Cooking log recorded and sends the link', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    const cookedItem = { id: 41, reference: 'Chicken curry', value: 82, unit: '°C', passed: true, point: 'Cooking', location_id: 1, recorded_at: '2026-12-03T10:00:00Z', cooling_started: false }
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/monitoring/cooked') ? [cookedItem] : path.startsWith('/lots/search') ? [] : {}))
    const timeIn = { ...check(1, 'time_in', null, 'manual'), phase: 'start', trace_lots: true, min_value: 60, max_value: 100 }
    const cooling = { ...chiller([timeIn as unknown as ReturnType<typeof check>]), kind: 'Cooling' } as unknown as EquipmentItem
    render(<MonitoringRecordForm equipment={[cooling]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '70')
    const chip = await screen.findByRole('button', { name: /Chicken curry/ })
    expect(chip.textContent).toMatch(/3 Dec, /)  // the day it was cooked, not only the time
    await user.click(chip)
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { cooked_from_id: number; readings: { reference: string }[] } }]
    expect(call[1].body.cooked_from_id).toBe(41)
    expect(call[1].body.readings[0].reference).toBe('Chicken curry')
  })

  it('offers the thermometers in calibration, refuses the others, and sends the one chosen', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async (path: string) => (path.startsWith('/calibration/probes')
      ? [{ id: 7, code: 'TH-1', name: 'Kitchen probe', status: 'ok' }, { id: 8, code: 'TH-2', name: 'Old probe', status: 'overdue' }] : {}))
    render(<MonitoringRecordForm equipment={[chiller([check(1, 'morning_temperature', '08:00:00')])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    const picker = await screen.findByLabelText('Thermometer used')
    expect((screen.getByRole('option', { name: /Old probe.*overdue/ }) as HTMLOptionElement).disabled).toBe(true)
    await user.selectOptions(picker, '7')
    await user.type(screen.getByLabelText('Temperature'), '3')
    await user.click(screen.getByRole('button', { name: /^Save|Record/ }))
    const sent = mocks.api.mock.calls.find((c) => c[0] === '/monitoring/readings/batch')![1] as { body: { probe_id: number } }
    expect(sent.body.probe_id).toBe(7)
    mocks.api.mockImplementation(async () => ({}))
  })
  it('judges a core temperature by the type of food chosen, and sends the type', async () => {
    const user = userEvent.setup()
    mocks.geofence = false
    mocks.api.mockClear()
    mocks.api.mockImplementation(async () => ({}))
    const cooking = { ...check(1, 'lunch_core', '08:00:00'), min_value: 75, max_value: 120, food_limits: [{ name: 'Poultry', min_value: 75, max_value: 120 }, { name: 'Fish and seafood', min_value: 63, max_value: 120 }] }
    render(<MonitoringRecordForm equipment={[chiller([cooking as unknown as ReturnType<typeof check>])]} prefill={null} onSaved={() => {}} onClearRetest={() => {}} />)
    await user.selectOptions(screen.getByLabelText('Monitoring point'), '1')
    await user.type(screen.getByLabelText('Temperature'), '65')
    expect((screen.getByRole('button', { name: 'Record check' }) as HTMLButtonElement).disabled).toBe(true)  // no type of food yet
    await user.selectOptions(screen.getByLabelText('Type of food'), 'Poultry')
    expect(screen.getByText('Out of range')).toBeTruthy()
    await user.selectOptions(screen.getByLabelText('Type of food'), 'Fish and seafood')
    expect(screen.getByText('Within limits')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Record check' }))
    const call = mocks.api.mock.calls.find((c) => String(c[0]).includes('/readings/batch')) as unknown as [string, { body: { readings: { food_type: string }[] } }]
    expect(call[1].body.readings[0].food_type).toBe('Fish and seafood')
  })
})
