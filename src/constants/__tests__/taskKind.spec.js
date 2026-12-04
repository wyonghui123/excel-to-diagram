import { describe, it, expect } from 'vitest'
import {
  TASK_KIND_LABELS, MOVE_KINDS, BOARD_TAB_KINDS,
  taskKindLabel, isMoveKind
} from '../taskKind'
import * as taskKindModule from '../taskKind'

describe('taskKind 常量', () => {
  it('移动类 kind 有 warehouse_task 物理事实', () => {
    for (const kind of MOVE_KINDS) {
      expect(isMoveKind(kind)).toBe(true)
    }
    expect(isMoveKind('wms_pick')).toBe(true)
    expect(isMoveKind('wms_count')).toBe(false)
  })

  it('未知 kind 回退原文', () => {
    expect(taskKindLabel('not_a_kind')).toBe('not_a_kind')
    expect(taskKindLabel('')).toBe('')
  })

  it('Tab 顺序移动类在前、非移动类在后', () => {
    const move = BOARD_TAB_KINDS.filter(k => isMoveKind(k))
    const nonMove = BOARD_TAB_KINDS.filter(k => !isMoveKind(k))
    expect(move.length).toBe(MOVE_KINDS.length)
    expect(nonMove.length).toBeGreaterThan(0)
    expect(BOARD_TAB_KINDS.indexOf(move[0])).toBe(0)
    expect(BOARD_TAB_KINDS.indexOf(move[move.length - 1]))
      .toBeLessThan(BOARD_TAB_KINDS.indexOf(nonMove[0]))
  })

  it('不再维护手持白名单常量（准入由后端 profile 决定）', () => {
    expect(taskKindModule.MOBILE_TASK_KINDS).toBeUndefined()
    for (const kind of MOVE_KINDS) expect(isMoveKind(kind)).toBe(true)
  })

  it('标签字典覆盖主要 kind', () => {
    expect(TASK_KIND_LABELS.wms_pick).toBe('拣货')
    expect(TASK_KIND_LABELS.wms_count).toBe('盘点')
  })
})
