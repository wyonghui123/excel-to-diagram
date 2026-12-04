import { PAGE_TYPE_ROUTE_TEMPLATES } from '@/router/pageRegistry'

export function resolveRoutePath(menu) {
  if (menu.menu_path) return menu.menu_path

  const template = menu.route_template || PAGE_TYPE_ROUTE_TEMPLATES[menu.page_type]

  if (!template) {
    return `/${(menu.menu_code || menu.primary_object_type || 'unknown').replace(/_/g, '-')}`
  }

  return template
    .replace(/\{primary_object_type\}/g, menu.primary_object_type || '')
    .replace(/\{menu_code\}/g, menu.menu_code || '')
    .replace(/\{id\}/g, ':id')
    .replace(/_/g, '-')
}
