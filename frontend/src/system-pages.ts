export const systemPages = [
  { id: 'status', label: '状态表', icon: 'activity', component: () => import('./views/system/StatusWorkspace.vue') },
  { id: 'space', label: '空间', icon: 'folder', component: () => import('./views/system/SpaceWorkspace.vue') },
  { id: 'planning', label: '定时任务', icon: 'clock', component: () => import('./views/system/PlanningWorkspace.vue') },
  { id: 'team', label: '专业团队', icon: 'people', component: () => import('./views/system/team/App.vue'), legacy: true, aliases: ['/team'] },
  { id: 'scripts', label: '事件与脚本', icon: 'code', component: () => import('./views/system/scripts/App.vue'), legacy: true },
].map(page => ({
  ...page,
  path: '/system/' + page.id,
  aliases: [...(page.aliases ?? []), ...(page.legacy ? ['/extensions/' + page.id + '/manage'] : [])],
}))
