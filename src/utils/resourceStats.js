/**
 * resourceStats.js - 资源页指标条声明选择器（N1a）
 *
 * 元数据契约：`list.stats.metrics[] = {key, label, placement?, suffix?, title?}`
 *   - placement=card（默认）：独立指标卡，值取 `statsData[key]`
 *   - placement=hint：右侧补充说明，按声明顺序用 ` · ` 连接
 *
 * 设计约束：声明缺失或数据缺失时返回空集合，调用方据此回落历史硬编码渲染，
 * 保证「未声明即原行为」；本模块是纯函数，便于单测。
 */

function isUsable(data, key) {
  return !!data && typeof data === 'object' && data[key] !== undefined
}

export function pickCardMetrics(metrics, data) {
  if (!Array.isArray(metrics) || !data || typeof data !== 'object') return []
  return metrics.filter(item => item
    && (item.placement || 'card') === 'card'
    && isUsable(data, item.key))
}

export function buildHintText(metrics, data) {
  if (!Array.isArray(metrics) || !data || typeof data !== 'object') return ''
  return metrics
    .filter(item => item
      && item.placement === 'hint'
      && data[item.key] !== undefined
      && data[item.key] !== null)
    .map(item => `${item.label} ${data[item.key]}${item.suffix || ''}`)
    .join(' · ')
}
