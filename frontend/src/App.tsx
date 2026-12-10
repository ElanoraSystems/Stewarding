import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useParams } from 'react-router-dom'
import { AppLayout } from '@/components/AppLayout'
import { RequireModule } from '@/components/RequireModule'
import { useAuth } from '@/lib/auth'
import { ChangePasswordPage } from '@/pages/ChangePasswordPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { LoginPage } from '@/pages/LoginPage'

// every page except the first screens loads on demand, so the first download is small
const AttendancePage = lazy(() => import('@/pages/AttendancePage').then((m) => ({ default: m.AttendancePage })))
const AuditPage = lazy(() => import('@/pages/AuditPage').then((m) => ({ default: m.AuditPage })))
const BreakagePage = lazy(() => import('@/pages/BreakagePage').then((m) => ({ default: m.BreakagePage })))
const TraceabilityPage = lazy(() => import('@/pages/TraceabilityPage').then((m) => ({ default: m.TraceabilityPage })))
const CheckInPage = lazy(() => import('@/pages/CheckInPage').then((m) => ({ default: m.CheckInPage })))
const SchedulePage = lazy(() => import('@/pages/SchedulePage').then((m) => ({ default: m.SchedulePage })))
const CountSheetPage = lazy(() => import('@/pages/CountSheetPage').then((m) => ({ default: m.CountSheetPage })))
const ChecklistsPage = lazy(() => import('@/pages/ChecklistsPage').then((m) => ({ default: m.ChecklistsPage })))
const EmployeesPage = lazy(() => import('@/pages/EmployeesPage').then((m) => ({ default: m.EmployeesPage })))
const InventoryPage = lazy(() => import('@/pages/InventoryPage').then((m) => ({ default: m.InventoryPage })))
const ModulePage = lazy(() => import('@/pages/ModulePage').then((m) => ({ default: m.ModulePage })))
const ScanPage = lazy(() => import('@/pages/ScanPage').then((m) => ({ default: m.ScanPage })))
const ProfilePage = lazy(() => import('@/pages/ProfilePage').then((m) => ({ default: m.ProfilePage })))
const ReportsPage = lazy(() => import('@/pages/ReportsPage').then((m) => ({ default: m.ReportsPage })))
const LotPage = lazy(() => import('@/pages/trace/LotPage').then((m) => ({ default: m.LotPage })))
const RosterPage = lazy(() => import('@/pages/RosterPage').then((m) => ({ default: m.RosterPage })))
const SettingsPage = lazy(() => import('@/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const TasksPage = lazy(() => import('@/pages/TasksPage').then((m) => ({ default: m.TasksPage })))
const StockMovementsPage = lazy(() => import('@/pages/StockMovementsPage').then((m) => ({ default: m.StockMovementsPage })))
const CalibrationPage = lazy(() => import('@/pages/CalibrationPage').then((m) => ({ default: m.CalibrationPage })))
const AllergenPage = lazy(() => import('@/pages/AllergenPage').then((m) => ({ default: m.AllergenPage })))
const CapaPage = lazy(() => import('@/pages/CapaPage').then((m) => ({ default: m.CapaPage })))
const CompliancePage = lazy(() => import('@/pages/CompliancePage').then((m) => ({ default: m.CompliancePage })))
const HygienePage = lazy(() => import('@/pages/HygienePage').then((m) => ({ default: m.HygienePage })))
const MyHygienePage = lazy(() => import('@/pages/MyHygienePage').then((m) => ({ default: m.MyHygienePage })))
const PestPage = lazy(() => import('@/pages/PestPage').then((m) => ({ default: m.PestPage })))
const MonitoringPage = lazy(() => import('@/pages/MonitoringPage').then((m) => ({ default: m.MonitoringPage })))
const TrainingCoursePage = lazy(() => import('@/pages/training/TrainingCoursePage').then((m) => ({ default: m.TrainingCoursePage })))
const TrainingPage = lazy(() => import('@/pages/training/TrainingPage').then((m) => ({ default: m.TrainingPage })))

/** The address in a label's QR code: opens that lot in Food Traceability. */
function LotLink() {
  const { code = '' } = useParams()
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
        <Route path="l/:code" element={<RequireModule module="traceability"><LotLink /></RequireModule>} />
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
