import type { PluginPage } from './types'
import { systemPages } from './system-pages'
export interface NavItem {
  path: string
  label: string
  icon: string
  order: number
  routeName?: string
}
export interface NavGroup {
  label: string
  order: number
  items: NavItem[]
}
export function buildNavigation(pages: PluginPage[]): NavGroup[] {
  const groups: NavGroup[] = [
    {
      label: '工作台',
      order: 10,
      items: [
        { path: '/', label: '主导览', icon: 'dashboard', order: 0 },
        { path: '/chat', label: '主对话', icon: 'chat', order: 5 },
        { path: '/activity', label: '活动中心', icon: 'events', order: 10 },
      ],
    },
    {
      label: '智能体',
      order: 20,
      items: [
        ['model', '模型', 'model'],
        ['agents', '智能体', 'persona'],
        ['plugins', '插件与工具', 'plugins'],
        ['settings', '设置', 'settings'],
      ].map(([path, label, icon], order) => ({ path: '/' + path, label: label!, icon: icon!, order })),
    },
    {
      label: '系统功能',
      order: 30,
      items: systemPages.map((page, order) => ({
        path: page.path, label: page.label, icon: page.icon, order, routeName: 'system:' + page.id,
      })),
    },
  ]
  for (const page of pages) {
    const label = page.group
    let group = groups.find((item) => item.label === label)
    if (!group) {
      group = { label, order: page.group_order, items: [] }
      groups.push(group)
    }
    group.items.push({ path: page.route, label: page.title, icon: page.icon, order: page.order + 10,
      routeName: `extension:${page.plugin_id}:${page.id}` })
  }
  return groups
    .sort((a, b) => a.order - b.order)
    .map((g) => ({ ...g, items: g.items.sort((a, b) => a.order - b.order) }))
}
