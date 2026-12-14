import { describe, it, expect } from 'vitest'
import fs from 'fs'
import path from 'path'
import {
  PAGE_TYPE, PAGE_TYPE_COMPONENTS, PAGE_TYPE_ROUTE_TEMPLATES
} from '../pageRegistry'
import { resolveRoutePath } from '@/utils/routeTemplate'

const SRC_ROOT = path.resolve(__dirname, '../..')
const read = (rel) => fs.readFileSync(path.join(SRC_ROOT, rel), 'utf8')

describe('pageRegistry 唯一真源（T6）', () => {
  it('组件型 page_type 都有懒加载组件，custom_page/dashboard 不注册组件', () => {
    for (const type of [
      PAGE_TYPE.OBJECT_LIST, PAGE_TYPE.OBJECT_DETAIL, PAGE_TYPE.MULTI_OBJECT_HUB,
      PAGE_TYPE.REPORT, PAGE_TYPE.RULE_CENTER, PAGE_TYPE.WORKLIST
    ]) {
      expect(typeof PAGE_TYPE_COMPONENTS[type]).toBe('function')
    }
    expect(PAGE_TYPE_COMPONENTS[PAGE_TYPE.CUSTOM_PAGE]).toBeUndefined()
    expect(PAGE_TYPE_COMPONENTS[PAGE_TYPE.DASHBOARD]).toBeUndefined()
  })

  it('worklist 复用资源页壳，路径模板按菜单编码（N1c）', () => {
    expect(PAGE_TYPE.WORKLIST).toBe('worklist')
    expect(PAGE_TYPE_ROUTE_TEMPLATES[PAGE_TYPE.WORKLIST]).toBe('/{menu_code}')
  })

  it('默认路径模板按 page_type 解析', () => {
    expect(PAGE_TYPE_ROUTE_TEMPLATES[PAGE_TYPE.OBJECT_LIST]).toBe('/objects/{primary_object_type}')
    expect(PAGE_TYPE_ROUTE_TEMPLATES[PAGE_TYPE.OBJECT_DETAIL]).toBe('/objects/{primary_object_type}/{id}')
    expect(PAGE_TYPE_ROUTE_TEMPLATES[PAGE_TYPE.MULTI_OBJECT_HUB]).toBe('/{menu_code}')
  })

  it('resolveRoutePath 优先 menu_path，未知 page_type 回退 slug', () => {
    expect(resolveRoutePath({ menu_path: '/custom', page_type: PAGE_TYPE.OBJECT_LIST })).toBe('/custom')
    expect(resolveRoutePath({
      page_type: PAGE_TYPE.OBJECT_LIST, primary_object_type: 'work_order'
    })).toBe('/objects/work-order')
    expect(resolveRoutePath({
      page_type: PAGE_TYPE.OBJECT_DETAIL, primary_object_type: 'work_order'
    })).toBe('/objects/work-order/:id')
    expect(resolveRoutePath({ page_type: 'unknown_type', menu_code: 'my_page' })).toBe('/my-page')
  })

  it('4 个消费方均从 router/pageRegistry 取值，不再本地重复登记', () => {
    for (const rel of [
      'router/dynamicRoutes.js',
      'utils/routeTemplate.js',
      'composables/useMenuPermissions.js',
      'views/GenericTabContainer.vue'
    ]) {
      expect(read(rel)).toContain('@/router/pageRegistry')
    }
  })
})