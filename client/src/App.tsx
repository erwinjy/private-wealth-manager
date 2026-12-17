import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { AppShell } from './components/AppShell'
import { CutoffProvider } from './context/CutoffContext'
import { SessionBoundary } from './components/SessionBoundary'
import { AccountDetailPage, AccountsPage } from './pages/AccountsPage'
import { AttentionPage } from './pages/AttentionPage'
import { HomePage } from './pages/HomePage'
import { LedgerPage } from './pages/LedgerPage'
import { AssetsPage, LiabilitiesPage, LiabilityDetailPage, PhoneReceivePage } from './pages/ShellPages'
import { InboxItemPage, InboxPage } from './pages/InboxPages'
import { PortfolioPage } from './pages/PortfolioPage'
import { TransactionPage } from './pages/TransactionPage'
import { AIModelsPage, AIChatPage, SettingsPage } from './pages/AIModelsPage'
import { OperationsPage } from './pages/OperationsPage'
import './ai.css'
import './operations.css'
import './completion.css'
import { InsurancePage, CashflowPage } from './pages/PlanningOperationsPages'
import { PlanningPage, GoalsPage, BudgetsPage, FamilyPage, ReportsPage, PositionsPage, RealAssetsPage, RealAssetDetailPage } from './pages/CoreModulePages'

const router = createBrowserRouter([{ path: '/', element: <AppShell/>, children: [
  { index: true, element: <HomePage/> }, { path: 'assets', element: <AssetsPage/> }, { path: 'accounts', element: <AccountsPage/> }, { path: 'accounts/:accountId', element: <AccountDetailPage/> }, { path: 'ledger', element: <LedgerPage/> }, { path: 'transactions/:transactionId', element: <TransactionPage/> }, { path: 'liabilities', element: <LiabilitiesPage/> }, { path: 'liabilities/:liabilityId', element: <LiabilityDetailPage/> }, { path: 'attention', element: <AttentionPage/> }, { path: 'inbox', element: <InboxPage/> }, { path: 'inbox/phone', element: <PhoneReceivePage/> }, { path: 'inbox/items/:itemId', element: <InboxItemPage/> },
  { path: 'reports', element: <ReportsPage/> },
  { path: 'planning', element: <PlanningPage/> },
  { path: 'planning/goals', element: <GoalsPage/> },
  { path: 'planning/budgets', element: <BudgetsPage/> },
  { path: 'planning/cashflow', element: <CashflowPage/> },
  { path: 'protection/insurance', element: <InsurancePage/> },
  { path: 'family', element: <FamilyPage/> },
  { path: 'positions', element: <PositionsPage/> },
  { path: 'portfolio/:moduleId', element: <PortfolioPage/> },
  { path: 'real-assets', element: <RealAssetsPage/> },
  { path: 'real-assets/:assetId', element: <RealAssetDetailPage/> },
  { path: 'settings', element: <SettingsPage/> },
  { path: 'settings/system/operations', element: <OperationsPage/> },
  { path: 'settings/ai-models', element: <AIModelsPage/> },
  { path: 'ai/chat', element: <AIChatPage/> },
] }])
export default function App() { return <SessionBoundary><CutoffProvider><RouterProvider router={router}/></CutoffProvider></SessionBoundary> }
