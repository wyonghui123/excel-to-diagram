import { describe, it, expect } from 'vitest'
import {
  conditionsToTree,
  treeToConditions,
} from '../approvalPolicyConditions'

describe('approval any_group grouping', () => {
  const conditions = [
    { field_id: 'gross_amount', operator: 'ge', value: 100, group_no: 1 },
    { field_id: 'status', operator: 'eq', value: 'urgent', group_no: 1 },
    { field_id: 'net_amount', operator: 'ge', value: 5, group_no: 2 },
  ]

  it('builds one-level OR-of-AND tree and roundtrips group_no', () => {
    const tree = conditionsToTree(conditions, [], 'any_group')
    expect(tree.connector).toBe('OR')
    expect(tree.children).toHaveLength(2)
    expect(tree.children[0].connector).toBe('AND')
    expect(tree.children[0].children).toHaveLength(2)
    expect(tree.children[1].children).toHaveLength(1)
    const back = treeToConditions(tree, 'any_group')
    expect(back).toEqual([
      { field_id: 'gross_amount', operator: 'ge', value: 100, group_no: 1 },
      { field_id: 'status', operator: 'eq', value: 'urgent', group_no: 1 },
      { field_id: 'net_amount', operator: 'ge', value: 5, group_no: 2 },
    ])
  })

  it('keeps default all mode flat AND without group_no', () => {
    const tree = conditionsToTree(conditions, [])
    expect(tree.connector).toBe('AND')
    expect(tree.children).toHaveLength(3)
    expect(treeToConditions(tree)).toEqual([
      { field_id: 'gross_amount', operator: 'ge', value: 100 },
      { field_id: 'status', operator: 'eq', value: 'urgent' },
      { field_id: 'net_amount', operator: 'ge', value: 5 },
    ])
  })
})
