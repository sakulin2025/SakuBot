import { createRouter, createWebHashHistory } from 'vue-router'
import type { RouteLocationGeneric } from 'vue-router'
import { systemPages } from './system-pages'

const groupedSystemPages = [
  { paths: ['/system/affect'], page: 'status', tab: 'affect' },
  { paths: ['/system/states', '/extensions/states/manage'], page: 'status', tab: 'states' },
  { paths: ['/system/calendar', '/extensions/calendar/manage'], page: 'planning', tab: 'calendar' },
  { paths: ['/system/timers', '/extensions/timers/manage', '/schedules'], page: 'planning', tab: 'timers' },
  { paths: ['/system/workspace', '/extensions/workspace/manage', '/workspace'], page: 'space', tab: 'workspace' },
  { paths: ['/system/apis', '/extensions/apis/manage'], page: 'space', tab: 'endpoints' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', component: () => import('./views/OverviewView.vue') },
    { path: '/chat', component: () => import('./views/ChatView.vue') },
    { path: '/model', component: () => import('./views/ModelWorkspace.vue') },
    { path: '/providers', redirect: (to) => ({ path: '/model', query: { ...to.query, tab: 'providers' } }) },
    { path: '/persona', redirect: '/personas' },
    { path: '/agents', component: () => import('./views/AgentWorkspace.vue') },
    { path: '/personas', redirect: to => ({ path: '/agents', query: { ...to.query, tab: 'personas' } }) },
    { path: '/settings', component: () => import('./views/RuntimeSettingsView.vue') },
    ...['/system/memory', '/extensions/memory/manage', '/memories'].map(path => ({
      path,
      redirect: (to: RouteLocationGeneric) => ({ path: '/settings', query: { ...to.query, tab: 'memory' }, hash: to.hash }),
    })),
    ...['/system/web', '/extensions/web/manage'].map(path => ({
      path,
      redirect: (to: RouteLocationGeneric) => ({ path: '/settings', query: { ...to.query, tab: 'execution' }, hash: to.hash }),
    })),
    { path: '/message-processing', redirect: '/settings' },
    { path: '/plugins', component: () => import('./views/PluginWorkspace.vue') },
    { path: '/activity', component: () => import('./views/ActivityWorkspace.vue') },
    ...['events', 'logs', 'tool-calls', 'runs', 'deliveries'].map((tab) => ({
      path: '/' + tab,
      redirect: (to: RouteLocationGeneric) => ({
        path: '/activity',
        query: { ...to.query, tab },
      }),
    })),
    { path: '/functions', redirect: to => ({ path: '/plugins', query: { ...to.query, tab: to.query.tab === 'skills' ? 'skills' : 'functions' } }) },
    { path: '/system/skills', redirect: to => ({ path: '/plugins', query: { ...to.query, tab: 'skills' }, hash: to.hash }) },
    ...groupedSystemPages.flatMap(({ paths, page, tab }) => paths.map(path => ({
      path,
      redirect: (to: RouteLocationGeneric) => ({ name: 'system:' + page, query: { ...to.query, tab }, hash: to.hash }),
    }))),
    ...systemPages.map(page => ({
      path: page.path,
      alias: page.aliases,
      name: 'system:' + page.id,
      component: page.component,
    })),
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('./views/NotFoundView.vue') },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(to => {
  if (to.path === '/agents' && to.query.tab === 'affect') {
    return { name: 'system:status', query: to.query, hash: to.hash, replace: true }
  }
})

router.onError((error, to) => {
  if (/Failed to fetch dynamically imported module|Importing a module script failed|Loading chunk|Failed to load module script/i.test(String(error))) {
    const key = 'sakubot:chunk-reload:' + to.fullPath
    const previous = Number(sessionStorage.getItem(key) || 0)
    if (Date.now() - previous > 60000) {
      sessionStorage.setItem(key, String(Date.now()))
      location.replace(location.pathname + location.search + '#' + to.fullPath)
      location.reload()
      return
    }
  }
  window.dispatchEvent(new CustomEvent('sakubot-navigation-error', { detail: '页面加载失败，请刷新后重试' }))
})
