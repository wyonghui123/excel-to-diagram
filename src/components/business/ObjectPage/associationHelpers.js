/**
 * [T14 拆分] AssociationSection 共享查询结果归一化工具。
 */
export function normalizeQueryItems(res) {
  const items = res?.data?.items
    || (Array.isArray(res?.data) ? res.data : (Array.isArray(res) ? res : []))
  return Array.isArray(items) ? items : []
}