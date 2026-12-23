export const systemPages = [
  { id: 'space', label: '游乐场', icon: 'folder', component: () => import('./views/system/SpaceWorkspace.vue') },
  { id: 'planning', label: '待办清单', icon: 'clock', component: () => import('./views/system/PlanningWorkspace.vue') },
].map(page => ({
  ...page,
  path: '/system/' + page.id,
}))
