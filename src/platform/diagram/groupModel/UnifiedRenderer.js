import { isTerminalGroup } from './types.js'
// [平台化 2026-12-04] 图表语法工具统一经平台门面消费（纯 JS 子入口，不引入 Vue/渲染库）
import { getArrowSyntax, sanitizeLabel } from '@/platform/diagram/syntax.js'

// [DBG 2026-09-04] services 层 pure class 不能接 Vue composable; 探测 window.__archPage.debug
//   仅在 ?mode=debug 时打 console; 生产静默. 之前 12 处裸 console.log 在产线刷屏 (715+ 条/渲染 +
//   4.3 万字符子 dump), 是浏览器日志头号噪音源. 排查者仍可调 __archPage.debug.getLogs() 取全量.
const _urDebug = () => (typeof window !== 'undefined' && window.__archPage && window.__archPage.debug) || null
const _urLog = (...args) => {
  const dbg = _urDebug()
  if (dbg && dbg.isDebug) dbg.debugLog(...args)
}
const _urTrace = (...args) => {
  // buffer-only: 子 dump / 子项渲染 trace 即使在 debug 模式也不打 console
  const dbg = _urDebug()
  if (dbg && dbg.isDebug && typeof dbg.debugTrace === 'function') dbg.debugTrace(...args)
}

export class UnifiedRenderer {
  static render(groupModel, links, chartType, options = {}) {
    const flattenedGroups = groupModel.getFlattenedGroups()
    _urLog('[UnifiedRenderer] flattenedGroups count:', flattenedGroups.length)
    flattenedGroups.forEach((g, i) => {
      _urTrace(`  [${i}] id=${g.id}, type=${g.type}, title=${g.title}, isTerminal=${isTerminalGroup(g, chartType)}, children=${JSON.stringify(g.children?.map(c => c.id || c))}, enabled=${g.enabled}, _disabledAncestorPath=${JSON.stringify(g._disabledAncestorPath)}`)
    })

    const codeToIdMap = new Map()
    flattenedGroups.forEach(group => {
      const code = group.elementRef?.code
      // 关键修复 v26: 只让终端节点 (BO/SM) 的 code 进入 codeToIdMap
      // 否则 SD_TEST600 (sub_domain) 和 BO_TEST600 (business_object) code 都是 "TEST600"
      // → 后注册的会覆盖先注册的 (SD 通常在前, 导致 link source 变成 SD_TEST600)
      if (code && isTerminalGroup(group, chartType)) {
        codeToIdMap.set(code, group.id)
      }
    })

    let code = options.layoutEngine === 'elk'
      ? 'flowchart-elk LR\n'
      : 'flowchart LR\n'

    const processedGroups = new Set()
    const childIds = new Set()
    flattenedGroups.forEach(g => {
      if (g.children && g.children.length > 0) {
        g.children.forEach(c => {
          if (c.id) childIds.add(c.id)
        })
      }
    })
    const rootGroups = flattenedGroups.filter(g => !childIds.has(g.id))
    _urLog('[UnifiedRenderer] rootGroups count:', rootGroups.length)

    rootGroups.forEach(group => {
      if (!processedGroups.has(group.id)) {
        code += UnifiedRenderer.renderGroupFromFlattened(group, flattenedGroups, chartType, 0, processedGroups)
      }
    })

    links.forEach(link => {
      const sourceId = codeToIdMap.get(link.source) || link.source
      const targetId = codeToIdMap.get(link.target) || link.target
      if (sourceId && targetId) {
        // [v40 修复] 之前硬编码 `-->${labelPart}`, 双向关系不渲染 <-->
        // 现在改用 getArrowSyntax, 支持:
        //   1) 双向 (link.relationDirection === '双向') → <-- text -->
        //   2) 单向 (其它)                          → -->|"text"|
        //   3) label 安全转义 (| → /, 换行 → 空格, " → ')
        // label 优先级: link.label (unifiedLinks 里映射的 rel.code) > link.code > link.relationCode
        const labelText = link.label || link.code || link.relationCode || ''
        code += getArrowSyntax(sourceId, targetId, labelText, link)
      }
    })

    processedGroups.clear()
    rootGroups.forEach(group => {
      if (!processedGroups.has(group.id)) {
        code += UnifiedRenderer.renderStylesFromFlattened(group, flattenedGroups, chartType, processedGroups)
      }
    })

    return code
  }

  static renderGroupFromFlattened(group, flattenedGroups, chartType, depth, processedGroups) {
    if (processedGroups.has(group.id)) {
      return ''
    }
    processedGroups.add(group.id)

    const isTerminal = isTerminalGroup(group, chartType)
    const indent = '  '.repeat(depth + 1)
    let code = ''

    const disabledPath = group._disabledAncestorPath
    const displayTitle = disabledPath && disabledPath.length > 0
      ? `${group.title}（${disabledPath.join(' / ')}）`
      : (group.title || group.elementRef?.name || group.id)

    _urLog(`[UnifiedRenderer] renderGroup: id=${group.id}, type=${group.type}, isTerminal=${isTerminal}, title=${displayTitle}, children=${group.children?.length}, _disabledAncestorPath=${JSON.stringify(disabledPath)}`)

    if (isTerminal) {
      const displayCode = group.elementRef?.code ? `\\n(${group.elementRef.code})` : ''
      const centerMark = group.isCenter ? '◆ ' : ''
      code += `${indent}${group.id}["${centerMark}${group.title}${displayCode}"]\n`
    } else {
      code += `${indent}subgraph ${group.id}["${displayTitle}"]\n`
      code += `${indent}  direction ${group.layout?.direction || 'TB'}\n`

      if (group.children && group.children.length > 0) {
        const childrenMap = new Map()
        flattenedGroups.forEach(g => {
          childrenMap.set(g.id, g)
        })

        _urLog(`[UnifiedRenderer] container ${group.id} has ${group.children.length} children`)

        group.children.forEach(childRef => {
          const child = childRef.id ? childRef : childrenMap.get(childRef)
          if (child) {
            // 检查 child 是否是终端节点（SM 或 BO）
            const childIsTerminal = isTerminalGroup(child, chartType)
            if (childIsTerminal) {
              // 终端节点直接渲染，不递归
              const childTitle = child.title || child.name || child.id
              const childCode = child.elementRef?.code || child.code || ''
              const displayCode = childCode ? `\\n(${childCode})` : ''
              const centerMark = child.isCenter ? '◆ ' : ''
              const childDisabledPath = child._disabledAncestorPath
              const childDisplayTitle = childDisabledPath && childDisabledPath.length > 0
                ? `${childTitle}（${childDisabledPath.join(' / ')}）`
                : childTitle
              _urTrace(`[UnifiedRenderer]   rendering child ${child.id} as terminal: ${childDisplayTitle}`)
              code += `${indent}  ${child.id}["${centerMark}${childDisplayTitle}${displayCode}"]\n`
            } else if (!processedGroups.has(child.id)) {
              _urTrace(`[UnifiedRenderer]   rendering child ${child.id}`)
              code += UnifiedRenderer.renderGroupFromFlattened(child, flattenedGroups, chartType, depth + 1, processedGroups)
            } else {
              _urTrace(`[UnifiedRenderer]   child ${child.id} already processed`)
            }
          } else {
            _urTrace(`[UnifiedRenderer]   child NOT FOUND:`, childRef)
          }
        })
      }

      // 渲染 containers（终端节点）- 兼容旧结构
      if (group.containers && group.containers.length > 0) {
        _urLog(`[UnifiedRenderer] container ${group.id} has ${group.containers.length} containers`)
        group.containers.forEach(container => {
          const isContainerTerminal = isTerminalGroup(container, chartType)
          if (isContainerTerminal) {
            const containerTitle = container.title || container.name || container.id
            const containerCode = container.elementRef?.code || container.code || ''
            const displayCode = containerCode ? `\\n(${containerCode})` : ''
            const centerMark = container.isCenter ? '◆ ' : ''
            const containerDisabledPath = container._disabledAncestorPath
            const containerDisplayTitle = containerDisabledPath && containerDisabledPath.length > 0
              ? `${containerTitle}（${containerDisabledPath.join(' / ')}）`
              : containerTitle
            _urTrace(`[UnifiedRenderer]   rendering container ${container.id} as terminal: ${containerDisplayTitle}`)
            code += `${indent}  ${container.id}["${centerMark}${containerDisplayTitle}${displayCode}"]\n`
          }
        })
      } else if (!group.children || group.children.length === 0) {
        _urTrace(`[UnifiedRenderer] container ${group.id} has NO children and NO containers`)
      }

      code += `${indent}end\n`
    }

    return code
  }

  static renderStylesFromFlattened(group, flattenedGroups, chartType, processedGroups) {
    if (processedGroups.has(group.id)) {
      return ''
    }
    processedGroups.add(group.id)

    const isTerminal = isTerminalGroup(group, chartType)
    let code = ''

    if (isTerminal && group.color) {
      const textColor = group.textColor || 'black'
      code += `  style ${group.id} fill:${group.color},color:${textColor},stroke:${group.color}\n`
    } else if (!isTerminal) {
      if (group.color) {
        code += `  style ${group.id} fill:${group.color},stroke:#999,color:#333\n`
      }
      if (group._disabledAncestorPath && group._disabledAncestorPath.length > 0) {
        code += `  style ${group.id} stroke-dasharray:5 5,fill:#fafafa,stroke:#999\n`
      }
    }

    if (group.children && group.children.length > 0) {
      const childrenMap = new Map()
      flattenedGroups.forEach(g => {
        childrenMap.set(g.id, g)
      })

      group.children.forEach(childRef => {
        const child = childRef.id ? childRef : childrenMap.get(childRef)
        if (child && !processedGroups.has(child.id)) {
          code += UnifiedRenderer.renderStylesFromFlattened(child, flattenedGroups, chartType, processedGroups)
        }
      })
    }

    return code
  }
}
