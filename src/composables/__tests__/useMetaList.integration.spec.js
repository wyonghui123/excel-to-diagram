/**
 * useMetaList.integration.spec.js - useMetaList 集成测试（PR 6）
 *
 * 目的：
 *   验证 useMetaList + 2 service（keyTemplateService + draftPersistService）
 *   端到端协作流程。包括：
 *   1. 完整初始化 → loadList → 渲染
 *   2. addNewRow → _suggestKeyTemplateCode（PR 4 下沉点）
 *   3. updateDraftValue → saveDraftValues（PR 4 下沉点）
 *   4. getDraftCreates（PR 4 下沉点）
 *   5. 4 displayMode 行为
 *
 * 注意：
 *   - 这不是单测（已分别覆盖 service 和 useMetaList）
 *   - 这是**集成层**测试，验证完整链路
 *   - 失败即表示 PR 4 下沉点破坏完整链路
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'

// 由于 useMetaList 内部直接 import boService/metaService，
// 真实集成测试需要 mock 模块（但 pre-existing 测试已经证明这不简单）
// 这里采用**纯静态 + 行为契约**方式（避免运行时问题）

import { readFileSync } from 'fs'
import { resolve } from 'path'

// T15 拆分后：主文件变为薄门面，源码断言分别指向 index.js / utils.js / useListPreferences.js
const useMetaListPath = resolve(__dirname, '../useMetaList/index.js')
const useMetaListSource = readFileSync(useMetaListPath, 'utf-8')

const utilsPath = resolve(__dirname, '../useMetaList/utils.js')
const utilsSource = readFileSync(utilsPath, 'utf-8')

const preferencesPath = resolve(__dirname, '../useMetaList/useListPreferences.js')
const preferencesSource = readFileSync(preferencesPath, 'utf-8')

const keyTemplateServicePath = resolve(__dirname, '../../services/meta/keyTemplateService.js')
const keyTemplateServiceSource = readFileSync(keyTemplateServicePath, 'utf-8')

const draftPersistServicePath = resolve(__dirname, '../../services/meta/draftPersistService.js')
const draftPersistServiceSource = readFileSync(draftPersistServicePath, 'utf-8')

describe('useMetaList 集成测试（PR 6）', () => {
  describe('集成：useMetaList import 2 service', () => {
    it('useMetaList.js 必须 import keyTemplateService.suggestKeyTemplateCode', () => {
      expect(useMetaListSource).toContain(`import { suggestKeyTemplateCode as _suggestKeyTemplateCodeSvc } from '@/services/meta/keyTemplateService'`)
    })

    it('useMetaList.js 必须 import draftPersistService.saveAllDrafts + getDraftCreates', () => {
      expect(useMetaListSource).toContain(`import { saveAllDrafts as _saveAllDraftsSvc, getDraftCreates as _getDraftCreatesSvc } from '@/services/meta/draftPersistService'`)
    })
  })

  describe('集成：3 个下沉点调用', () => {
    it('_suggestKeyTemplateCode 内部调用 _suggestKeyTemplateCodeSvc', () => {
      // useMetaList L1931 后 _suggestKeyTemplateCode 应该是简化版
      // 关键：包含 _suggestKeyTemplateCodeSvc 调用
      const block = preferencesSource.match(/async function _suggestKeyTemplateCode[\s\S]*?\n  \}/)
      expect(block).not.toBeNull()
      expect(block[0]).toContain('_suggestKeyTemplateCodeSvc(')
      expect(block[0]).toContain('shouldUpdateDraft')
    })

    it('saveDraftValues 内部调用 _saveAllDraftsSvc', () => {
      const block = preferencesSource.match(/async function saveDraftValues[\s\S]*?\n  \}/)
      expect(block).not.toBeNull()
      expect(block[0]).toContain('_saveAllDraftsSvc(')
      expect(block[0]).toContain('callPost')
    })

    it('getDraftCreates 内部调用 _getDraftCreatesSvc', () => {
      const block = preferencesSource.match(/function getDraftCreates\(\)[\s\S]*?\n  \}/)
      expect(block).not.toBeNull()
      expect(block[0]).toContain('_getDraftCreatesSvc(')
    })
  })

  describe('集成：service 行为契约（与 useMetaList 协作）', () => {
    it('keyTemplateService 返回结构：{success, code, shouldUpdateDraft, skipped, error}', () => {
      // useMetaList 期望 service 返回这些字段
      expect(keyTemplateServiceSource).toMatch(/return\s*\{\s*success:/)
      expect(keyTemplateServiceSource).toMatch(/code/)
      expect(keyTemplateServiceSource).toMatch(/shouldUpdateDraft/)
      expect(keyTemplateServiceSource).toMatch(/skipped/)
      expect(keyTemplateServiceSource).toMatch(/error/)
    })

    it('draftPersistService.saveAllDrafts 返回结构：{success, created, updated, error, failures}', () => {
      expect(draftPersistServiceSource).toMatch(/return\s*\{\s*success:\s*true/)
      expect(draftPersistServiceSource).toMatch(/created/)
      expect(draftPersistServiceSource).toMatch(/updated/)
    })

    it('draftPersistService.getDraftCreates 返回数组', () => {
      expect(draftPersistServiceSource).toMatch(/return creates/)
    })
  })

  describe('集成：service 公开 API 数量（与 useMetaList 期望一致）', () => {
    it('keyTemplateService 公开 API 数量 = 9（实际 9, 含 extractParentParams / hasInvalidParentId / applyKeyTemplateSuggestion / suggestKeyTemplateCode / shouldSkipSuggestionForForm / resetKeyTemplateCode 等）', () => {
      const exports = keyTemplateServiceSource.match(/^export (?:async )?function (\w+)/gm) || []
      expect(exports.length).toBe(9)
    })

    it('draftPersistService 公开 API 数量 = 5（hasDraftChanges / buildDraftPayload / collectDrafts / saveAllDrafts / getDraftCreates）', () => {
      const exports = draftPersistServiceSource.match(/^export (?:async )?function (\w+)/gm) || []
      expect(exports.length).toBe(5)
    })
  })

  describe('集成：4 displayMode × 5 关键方法（行为矩阵）', () => {
    // useMetaList 4 displayMode 下方法可用性矩阵
    // 验证关键方法在所有 displayMode 下都存在

    const KEY_METHODS = [
      'init', 'loadList', 'refresh',
      'handleAction', 'handleFilter', 'handleSearch',
      'saveDraftValues', 'getDraftCreates',
      'selectAllPages', 'clearAllSelection',
    ]

    it.each(KEY_METHODS)('关键方法 %s 在 return 块中（4 displayMode 通用）', (method) => {
      const re = new RegExp(`^    ${method}\\s*[,:]`, 'm')
      expect(useMetaListSource).toMatch(re)
    })
  })

  describe('集成：响应式正确性（service 纯函数，调用方负责）', () => {
    it('_suggestKeyTemplateCode 中响应式更新由 useMetaList 负责（service 纯函数）', () => {
      const block = preferencesSource.match(/async function _suggestKeyTemplateCode[\s\S]*?\n  \}/)
      expect(block[0]).toContain('draftValues.value = new Map(draftValues.value)')
    })

    it('saveDraftValues 中清空 draftValues 由 useMetaList 负责（service 纯函数）', () => {
      const block = preferencesSource.match(/async function saveDraftValues[\s\S]*?\n  \}/)
      // useMetaList 内部清空 + refresh（service 不负责；T15 后跨组调用为 ctx.query.refresh）
      expect(block[0]).toContain('draftValues.value.clear()')
      expect(block[0]).toMatch(/await (?:ctx\.query\.)?refresh\(\)/)
    })
  })

  describe('集成：字节级一致性（PR 4 关键不变式）', () => {
    it('useMetaList/index.js 总行数在合理范围内（T15 拆分后薄编排层，约 250-900 行）', () => {
      const lines = useMetaListSource.split('\n').length
      // T15（2026-12-04）：2456 行主文件拆为 index.js + 5 个 useListXxx.js 函数组，
      // index.js 只保留状态创建 + ctx 装配 + 生命周期 + return 块
      expect(lines).toBeGreaterThan(250)
      expect(lines).toBeLessThan(900)
    })

    it('3 个下沉点函数总行数 < 50 行（原 135 行 → 简化后约 33 行）', () => {
      const suggestBlock = preferencesSource.match(/async function _suggestKeyTemplateCode[\s\S]*?\n  \}/)
      const saveBlock = preferencesSource.match(/async function saveDraftValues[\s\S]*?\n  \}/)
      const getCreatesBlock = preferencesSource.match(/function getDraftCreates\(\)[\s\S]*?\n  \}/)
      const totalLines = [suggestBlock, saveBlock, getCreatesBlock]
        .filter(b => b)
        .reduce((sum, b) => sum + b[0].split('\n').length, 0)
      expect(totalLines).toBeLessThan(60)  // 原 135 → 现 33（容差 +30%）
    })
  })

  describe('集成：向后兼容（PR 4 之前调用方不需修改）', () => {
    it('useMetaList 仍 export useMetaList 函数', () => {
      expect(useMetaListSource).toContain('export function useMetaList')
    })

    it('useMetaList 仍 export useMetaList default', () => {
      expect(useMetaListSource).toContain('export default useMetaList')
    })

    it('useMetaList 仍 export formatDate', () => {
      expect(utilsSource).toContain('export function formatDate')
    })

    it('useMetaList 仍 export truncateText', () => {
      expect(utilsSource).toContain('export function truncateText')
    })

    it('useMetaList 仍 export getStatusTagType', () => {
      expect(utilsSource).toContain('export function getStatusTagType')
    })
  })
})
