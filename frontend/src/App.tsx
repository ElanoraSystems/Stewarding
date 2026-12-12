import { Suspense } from 'react'
import { lazyPage } from '@/lib/lazyPage'
import { Navigate, Route, Routes, useParams } from 'react-router-dom'
import { AppLayout } from '@/components/AppLayout'
import { RequireModule } from '@/components/RequireModule'
import { useAuth } from '@/lib/auth'
import { ChangePasswordPage } from '@/pages/ChangePasswordPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { LabelCard } from '@/pages/LabelCard'
import { LoginPage } from '@/pages/LoginPage'

// every page except the first screens loads on demand, so the first download is small
const AttendancePage = lazyPage(() => import('@/pages/AttendancePage').then((m) => ({ default: m.AttendancePage })))
const AuditPage = lazyPage(() => import('@/pages/AuditPage').then((m) => ({ default: m.AuditPage })))
const BreakagePage = lazyPage(() => import('@/pages/BreakagePage').then((m) => ({ default: m.BreakagePage })))
const TraceabilityPage = lazyPage(() => import('@/pages/TraceabilityPage').then((m) => ({ default: m.TraceabilityPage })))
const CheckInPage = lazyPage(() => import('@/pages/CheckInPage').then((m) => ({ default: m.CheckInPage })))
const SchedulePage = lazyPage(() => import('@/pages/SchedulePage').then((m) => ({ default: m.SchedulePage })))
const CountSheetPage = lazyPage(() => import('@/pages/CountSheetPage').then((m) => ({ default: m.CountSheetPage })))
const ChecklistsPage = lazyPage(() => import('@/pages/ChecklistsPage').then((m) => ({ default: m.ChecklistsPage })))
const EmployeesPage = lazyPage(() => import('@/pages/EmployeesPage').then((m) => ({ default: m.EmployeesPage })))
const InventoryPage = lazyPage(() => import('@/pages/InventoryPage').then((m) => ({ default: m.InventoryPage })))
const ModulePage = lazyPage(() => import('@/pages/ModulePage').then((m) => ({ default: m.ModulePage })))
const ScanPage = lazyPage(() => import('@/pages/ScanPage').then((m) => ({ default: m.ScanPage })))
const ProfilePage = lazyPage(() => import('@/pages/ProfilePage').then((m) => ({ default: m.ProfilePage })))
const ReportsPage = lazyPage(() => import('@/pages/ReportsPage').then((m) => ({ default: m.ReportsPage })))
const LotPage = lazyPage(() => import('@/pages/trace/LotPage').then((m) => ({ default: m.LotPage })))
const RosterPage = lazyPage(() => import('@/pages/RosterPage').then((m) => ({ default: m.RosterPage })))
const SettingsPage = lazyPage(() => import('@/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const TasksPage = lazyPage(() => import('@/pages/TasksPage').then((m) => ({ default: m.TasksPage })))
const StockMovementsPage = lazyPage(() => import('@/pages/StockMovementsPage').then((m) => ({ default: m.StockMovementsPage })))
const CalibrationPage = lazyPage(() => import('@/pages/CalibrationPage').then((m) => ({ default: m.CalibrationPage })))
const AllergenPage = lazyPage(() => import('@/pages/AllergenPage').then((m) => ({ default: m.AllergenPage })))
const CapaPage = lazyPage(() => import('@/pages/CapaPage').then((m) => ({ default: m.CapaPage })))
const CompliancePage = lazyPage(() => import('@/pages/CompliancePage').then((m) => ({ default: m.CompliancePage })))
const HygienePage = lazyPage(() => import('@/pages/HygienePage').then((m) => ({ default: m.HygienePage })))
const MyHygienePage = lazyPage(() => import('@/pages/MyHygienePage').then((m) => ({ default: m.MyHygienePage })))
const PestPage = lazyPage(() => import('@/pages/PestPage').then((m) => ({ default: m.PestPage })))
const MonitoringPage = lazyPage(() => import('@/pages/MonitoringPage').then((m) => ({ default: m.MonitoringPage })))
const TrainingCoursePage = lazyPage(() => import('@/pages/training/TrainingCoursePage').then((m) => ({ default: m.TrainingCoursePage })))
const TrainingPage = lazyPage(() => import('@/pages/training/TrainingPage').then((m) => ({ default: m.TrainingPage })))

/** The address in a label's QR code: people with Food Traceability open that lot there; everyone else sees only the read-only label card. */
function LotLink() {
  const { code = '' } = useParams()
  const { me } = useAuth()
  if (!me?.modules.some((m) => m.key === 'traceability')) return <LabelCard />
  return <Navigate to={`/traceability?tab=lots&lot=${encodeURIComponent(code)}`} replace />
}

export default function App() {
  const { me, loading } = useAuth()
  if (loading) return <div className="p-8 text-sm text-ink-muted">Loading...</div>
  if (!me) return <LoginPage />
  if (me.change_required) return <ChangePasswordPage />

  return (
    <Suspense fallback={<div className="p-8 text-sm text-ink-muted">Loading...</div>}>
    <Routes>
      <Route path="count-sheet" element={<RequireModule module="stock-movements"><CountSheetPage /></RequireModule>} />
      <Route element={<AppLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="employees" element={<RequireModule module="employees"><EmployeesPage /></RequireModule>} />
        <Route path="check-in" element={<RequireModule module="check-in"><CheckInPage /></RequireModule>} />
        <Route path="my-schedule" element={<RequireModule module="my-schedule"><SchedulePage /></RequireModule>} />
        <Route path="attendance" element={<RequireModule module="attendance"><AttendancePage /></RequireModule>} />
        <Route path="roster" element={<RequireModule module="roster"><RosterPage /></RequireModule>} />
        <Route path="checklists" element={<RequireModule module="checklists"><ChecklistsPage /></RequireModule>} />
        <Route path="daily-checklists" element={<Navigate to="/checklists" replace />} />
        <Route path="weekly-checklists" element={<Navigate to="/checklists" replace />} />
        <Route path="monitoring" element={<RequireModule module="monitoring"><MonitoringPage /></RequireModule>} />
        <Route path="calibration" element={<RequireModule module="calibration"><CalibrationPage /></RequireModule>} />
        <Route path="capa" element={<RequireModule module="capa"><CapaPage /></RequireModule>} />
        <Route path="pest" element={<RequireModule module="pest"><PestPage /></RequireModule>} />
        <Route path="allergens" element={<RequireModule module="allergens"><AllergenPage /></RequireModule>} />
        <Route path="my-hygiene" element={<RequireModule module="my-hygiene"><MyHygienePage /></RequireModule>} />
        <Route path="hygiene" element={<RequireModule module="hygiene"><HygienePage /></RequireModule>} />
        <Route path="compliance" element={<RequireModule module="compliance"><CompliancePage /></RequireModule>} />
        <Route path="temperature" element={<Navigate to="/monitoring" replace />} />
        <Route path="equipment" element={<Navigate to="/settings/monitoring" replace />} />
        <Route path="inventory" element={<RequireModule module="inventory"><InventoryPage /></RequireModule>} />
        <Route path="crockery" element={<Navigate to="/inventory" replace />} />
        <Route path="smallware" element={<Navigate to="/inventory" replace />} />
        <Route path="stock-movements" element={<RequireModule module="stock-movements"><StockMovementsPage /></RequireModule>} />
        <Route path="breakage" element={<RequireModule module="breakage"><BreakagePage /></RequireModule>} />
        <Route path="l/:code" element={<LotLink />} />
        <Route path="traceability/lot/:id" element={<RequireModule module="traceability"><LotPage /></RequireModule>} />
        <Route path="traceability" element={<RequireModule module="traceability"><TraceabilityPage /></RequireModule>} />
        <Route path="training" element={<RequireModule module="training"><TrainingPage /></RequireModule>} />
        <Route path="training/:assignmentId" element={<RequireModule module="training"><TrainingCoursePage /></RequireModule>} />
        <Route path="tasks" element={<RequireModule module="tasks"><TasksPage /></RequireModule>} />
        <Route path="reports" element={<RequireModule module="reports"><ReportsPage /></RequireModule>} />
        <Route path="settings" element={<RequireModule module="settings"><SettingsPage /></RequireModule>} />
        <Route path="settings/:section" element={<RequireModule module="settings"><SettingsPage /></RequireModule>} />
        <Route path="audit" element={<RequireModule module="audit"><AuditPage /></RequireModule>} />
        <Route path="scan/:token" element={<ScanPage />} />
        <Route path="account" element={<ProfilePage />} />
        <Route path=":key" element={<ModulePage />} />
      </Route>
    </Routes>
    </Suspense>
  )
}
