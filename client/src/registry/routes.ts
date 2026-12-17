import { BarChart3, Bell, BookOpen, Building2, CircleDollarSign, FileText, HeartHandshake, Home, Landmark, MessageCircle, Settings, Upload, Users } from 'lucide-react'

export type RouteStatus = 'ACTIVE' | 'SHELL' | 'UNAVAILABLE'
export interface AppRoute { path: string; label: string; icon: typeof Home; capability?: string; status: RouteStatus; nav?: boolean }

export const routes: AppRoute[] = [
  { path: '/', label: '首页', icon: Home, capability: 'ui.wealth_map', status: 'ACTIVE', nav: true },
  { path: '/assets', label: '资产', icon: CircleDollarSign, status: 'ACTIVE', nav: true },
  { path: '/planning', label: '规划', icon: BarChart3, status: 'ACTIVE', nav: true },
  { path: '/accounts', label: '账户', icon: Landmark, capability: 'core.accounts', status: 'ACTIVE' },
  { path: '/ledger', label: '账本', icon: BookOpen, capability: 'core.ledger', status: 'ACTIVE', nav: true },
  { path: '/liabilities', label: '负债', icon: Building2, capability: 'api.liabilities', status: 'ACTIVE' },
  { path: '/attention', label: '待处理', icon: Bell, capability: 'core.reconciliation', status: 'ACTIVE' },
  { path: '/inbox', label: '财务收件箱', icon: Upload, capability: 'api.inbox', status: 'SHELL' },
  { path: '/reports', label: '报告', icon: FileText, status: 'ACTIVE', nav: true },
  { path: '/family', label: '家庭', icon: Users, status: 'ACTIVE', nav: true },
  { path: '/real-assets', label: '实物资产', icon: HeartHandshake, status: 'ACTIVE' },
  { path: '/positions', label: '投资持仓', icon: BarChart3, status: 'ACTIVE' },
  { path: '/planning/goals', label: '目标规划', icon: HeartHandshake, status: 'ACTIVE' },
  { path: '/planning/budgets', label: '预算计划', icon: BarChart3, status: 'ACTIVE' },
  { path: '/ai', label: '财富助手', icon: MessageCircle, capability: 'ui.ai_drawer_shell', status: 'UNAVAILABLE' },
  { path: '/settings', label: '设置', icon: Settings, status: 'ACTIVE', nav: true },
]

export const routeByPath = (path: string) => routes.find((route) => route.path === path)
