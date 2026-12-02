import type { RouteRecordRaw } from 'vue-router'

export const appShellChildren = [
  { path: '', redirect: { name: 'valuation' } },
  {
    path: 'valuation',
    name: 'valuation',
    component: () => import('@/views/FundsView.vue'),
    meta: {
      section: 'valuation',
      navLevel: 'primary',
      label: '估值',
      title: '基金估值',
      description: '查看盘中估值、官方净值、持仓收益与组合分析',
      order: 10,
      breadcrumb: '估值',
      sourceOwner: 'valuation',
      iconKey: 'valuation',
    },
  },
  {
    path: 'holdings',
    name: 'holdings',
    component: () => import('@/views/HoldingsWorkspace.vue'),
    meta: {
      section: 'holdings',
      navLevel: 'primary',
      label: '持仓',
      title: '持仓管理',
      description: '新增、修改或删除基金持仓',
      order: 20,
      breadcrumb: '持仓',
      sourceOwner: 'holdings',
      iconKey: 'holdings',
    },
  },
  {
    path: 'import',
    name: 'import',
    component: () => import('@/views/ImportView.vue'),
    meta: {
      section: 'import',
      navLevel: 'primary',
      label: '录入',
      title: '持仓录入',
      description: '识别截图并核对持仓变更',
      order: 30,
      breadcrumb: '录入',
      sourceOwner: 'import',
      iconKey: 'import',
    },
  },
  {
    path: 'simulation',
    name: 'simulation',
    component: () => import('@/views/SimulationView.vue'),
    meta: {
      section: 'simulation',
      navLevel: 'primary',
      label: '模拟',
      title: '模拟账户',
      description: '独立虚拟账户的资金、持仓与订单，与真实持仓分开记账',
      order: 40,
      breadcrumb: '模拟',
      sourceOwner: 'simulation',
      iconKey: 'simulation',
    },
  },
  { path: ':pathMatch(.*)*', redirect: { name: 'valuation' } },
] satisfies RouteRecordRaw[]
export const appRoutes = [
  {
    path: '/',
    component: () => import('@/layouts/AppLayout.vue'),
    children: appShellChildren,
  },
] satisfies RouteRecordRaw[]
