/**
 * Safe Expression Evaluator
 *
 * Replaces `new Function()` for evaluating YAML-defined condition expressions.
 * Based on exhaustive analysis of all actual expressions in the codebase:
 *   - "row.is_current !== true"
 *   - "record.status === 'draft'"
 *   - "record.status === 'approved'"
 *
 * Design principles:
 *   - Whitelist operators only (===, !==, ==, !=, >, <, >=, <=)
 *   - Compound conditions: `and` / `or` (top level), `in [..]` membership
 *   - Block prototype chain access (__proto__, constructor, prototype)
 *   - Fail-closed: return false on parse/evaluation errors (never grant by accident)
 *   - Zero external dependencies
 */

const FORBIDDEN_PATH_SEGMENTS = new Set([
  '__proto__', 'constructor', 'prototype',
  '__defineGetter__', '__defineSetter__', '__lookupGetter__', '__lookupSetter__',
])

const COMPARISON_OPS = ['===', '!==', '==', '!=', '>=', '<=', '>', '<']

function resolvePath(path, record, prefix) {
  if (typeof path !== 'string') return undefined
  path = path.trim()

  const cleanPath = path
    .replace(new RegExp('^' + escapeRegex(prefix) + '\\.'), '')
    .replace(/^record\./, '')
    .replace(/^self\./, '')

  const parts = cleanPath.split('.')
  for (const part of parts) {
    if (FORBIDDEN_PATH_SEGMENTS.has(part)) {
      throw new Error('Forbidden path access: ' + part)
    }
  }

  let value = record
  for (const part of parts) {
    if (value === null || value === undefined) return undefined
    value = value[part]
  }
  return value
}

function escapeRegex(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function resolveLiteral(str) {
  if (typeof str !== 'string') return str
  str = str.trim()
  if (str === 'true') return true
  if (str === 'false') return false
  if (str === 'null') return null
  if (str === 'undefined') return undefined
  if ((str.startsWith("'") && str.endsWith("'")) ||
      (str.startsWith('"') && str.endsWith('"'))) {
    return str.slice(1, -1)
  }
  const num = Number(str)
  if (!isNaN(num) && str !== '') return num
  return str
}

function findComparisonOp(expr) {
  for (let end = expr.length - 1; end >= 0; end--) {
    if (expr[end] === "'" || expr[end] === '"') {
      const quote = expr[end]
      end--
      while (end >= 0 && expr[end] !== quote) end--
      continue
    }
    const twoChar = expr.substring(end - 1, end + 1)
    if (twoChar === '==' || twoChar === '!=') {
      if (end >= 2) {
        const threeChar = expr.substring(end - 2, end + 1)
        if (threeChar === '===' || threeChar === '!==') {
          return { op: threeChar, index: end - 2 }
        }
      }
      return { op: twoChar, index: end - 1 }
    }
    if (twoChar === '>=' || twoChar === '<=') {
      return { op: twoChar, index: end - 1 }
    }
    const oneChar = expr[end]
    if (oneChar === '>' || oneChar === '<') {
      return { op: oneChar, index: end }
    }
  }
  return null
}

function compare(left, op, right) {
  switch (op) {
    case '===': return left === right
    case '!==': return left !== right
    case '==': return left == right
    case '!=': return left != right
    case '>': return left > right
    case '<': return left < right
    case '>=': return left >= right
    case '<=': return left <= right
    default: return false
  }
}

/**
 * Split an expression by a top-level keyword (e.g. " and " / " or " / " in "),
 * ignoring occurrences inside quotes or brackets.
 */
function splitTopLevel(expr, keyword) {
  const parts = []
  let quote = null
  let depth = 0
  let start = 0
  for (let i = 0; i < expr.length; i++) {
    const ch = expr[i]
    if (quote) {
      if (ch === quote) quote = null
      continue
    }
    if (ch === "'" || ch === '"') {
      quote = ch
      continue
    }
    if (ch === '[' || ch === '(') {
      depth++
      continue
    }
    if (ch === ']' || ch === ')') {
      depth--
      continue
    }
    if (depth === 0 && expr.startsWith(keyword, i)) {
      parts.push(expr.slice(start, i))
      start = i + keyword.length
      i = start - 1
    }
  }
  parts.push(expr.slice(start))
  return parts
}

/** Parse an array literal like ['planned', 'confirmed'] into resolved values. */
function parseArrayLiteral(raw) {
  const text = String(raw).trim()
  if (!text.startsWith('[') || !text.endsWith(']')) return null
  const inner = text.slice(1, -1).trim()
  if (!inner) return []
  return inner.split(',').map(item => resolveLiteral(item))
}

function evaluateClause(clause, record, prefix) {
  let working = clause.trim()
  let negate = false
  if (working.startsWith('!')) {
    negate = true
    working = working.substring(1).trim()
  }

  // `field in [a, b]` membership
  const inParts = splitTopLevel(working, ' in ')
  if (inParts.length === 2) {
    const list = parseArrayLiteral(inParts[1])
    if (list) {
      const leftValue = resolvePath(inParts[0], record, prefix)
      const result = list.some(v => v === leftValue || String(v) === String(leftValue))
      return negate ? !result : result
    }
  }

  const opInfo = findComparisonOp(working)
  if (opInfo) {
    const leftPath = working.substring(0, opInfo.index).trim()
    const rightRaw = working.substring(opInfo.index + opInfo.op.length).trim()

    const leftValue = resolvePath(leftPath, record, prefix)
    const rightValue = resolveLiteral(rightRaw)

    const result = compare(leftValue, opInfo.op, rightValue)
    return negate ? !result : result
  }

  const value = resolvePath(working, record, prefix)
  return negate ? !value : !!value
}

/**
 * [P-5 2026-12-14] 表达式编译缓存。
 * 背景：YAML 里的 legacy 字符串条件此前每次求值都重做顶层拆分、算子反向扫描，
 * 并在 `resolvePath` 里为每个子句新建一次 prefix 正则；详情分区/表单字段多时是纯重复劳动。
 * 做法：把「解析」与「求值」拆开，按 `(prefix, expr)` 缓存编译结果（上限 500，LRU 淘汰）。
 * 零行为变更：编译期只做纯字符串解析（拆分/算子/字面量），运行时仍是同一套比较语义；
 * 编译失败则不缓存结果、回落原「逐次解析」路径，错误信息与 fail-closed 行为保持一致。
 */
const COMPILED_CACHE_LIMIT = 500
const compiledCache = new Map()

function toPathParts(rawPath, prefix) {
  const cleanPath = String(rawPath).trim()
    .replace(new RegExp('^' + escapeRegex(prefix) + '\\.'), '')
    .replace(/^record\./, '')
    .replace(/^self\./, '')
  return cleanPath.split('.')
}

/** 与 resolvePath 同语义的「已解析路径」读取（禁止段在读取时检查，保证报错时机不变） */
function readPath(parts, record) {
  for (const part of parts) {
    if (FORBIDDEN_PATH_SEGMENTS.has(part)) {
      throw new Error('Forbidden path access: ' + part)
    }
  }
  let value = record
  for (const part of parts) {
    if (value === null || value === undefined) return undefined
    value = value[part]
  }
  return value
}

function compileClause(clause, prefix) {
  let working = clause.trim()
  let negate = false
  if (working.startsWith('!')) {
    negate = true
    working = working.substring(1).trim()
  }

  const inParts = splitTopLevel(working, ' in ')
  if (inParts.length === 2) {
    const list = parseArrayLiteral(inParts[1])
    if (list) {
      return { kind: 'in', negate, parts: toPathParts(inParts[0], prefix), list }
    }
  }

  const opInfo = findComparisonOp(working)
  if (opInfo) {
    const leftPath = working.substring(0, opInfo.index).trim()
    const rightRaw = working.substring(opInfo.index + opInfo.op.length).trim()
    return {
      kind: 'cmp',
      negate,
      parts: toPathParts(leftPath, prefix),
      op: opInfo.op,
      right: resolveLiteral(rightRaw)
    }
  }

  return { kind: 'truthy', negate, parts: toPathParts(working, prefix) }
}

function runClause(clause, record) {
  if (clause.kind === 'in') {
    const leftValue = readPath(clause.parts, record)
    const result = clause.list.some(v => v === leftValue || String(v) === String(leftValue))
    return clause.negate ? !result : result
  }
  if (clause.kind === 'cmp') {
    const leftValue = readPath(clause.parts, record)
    const result = compare(leftValue, clause.op, clause.right)
    return clause.negate ? !result : result
  }
  const value = readPath(clause.parts, record)
  return clause.negate ? !value : !!value
}

function compileExpression(trimmed, prefix) {
  // or 优先级低于 and：先拆 or，再在子句内拆 and
  const orParts = splitTopLevel(trimmed, ' or ')
  if (orParts.length > 1) {
    const groups = orParts.map(part =>
      splitTopLevel(part, ' and ').map(clause => compileClause(clause, prefix)))
    return record => groups.some(group => group.every(clause => runClause(clause, record)))
  }
  const clauses = splitTopLevel(trimmed, ' and ').map(clause => compileClause(clause, prefix))
  return record => clauses.every(clause => runClause(clause, record))
}

function getCompiled(trimmed, prefix) {
  const key = prefix + '\u0000' + trimmed
  if (compiledCache.has(key)) {
    const cached = compiledCache.get(key)
    compiledCache.delete(key)
    compiledCache.set(key, cached)
    return cached
  }
  let compiled = null
  try {
    compiled = compileExpression(trimmed, prefix)
  } catch {
    compiled = null
  }
  if (compiledCache.size >= COMPILED_CACHE_LIMIT) {
    compiledCache.delete(compiledCache.keys().next().value)
  }
  compiledCache.set(key, compiled)
  return compiled
}

/** 测试与调试用：清空 / 读取编译缓存条目数 */
export function clearCompiledCache() {
  compiledCache.clear()
}

export function getCompiledCacheSize() {
  return compiledCache.size
}

/** 原「逐次解析」路径：仅当编译失败时回落，语义与历史实现逐字一致 */
function evaluateUncached(trimmed, record, prefix) {
  const orParts = splitTopLevel(trimmed, ' or ')
  if (orParts.length > 1) {
    return orParts.some(part =>
      splitTopLevel(part, ' and ').every(clause => evaluateClause(clause, record, prefix))
    )
  }
  return splitTopLevel(trimmed, ' and ')
    .every(clause => evaluateClause(clause, record, prefix))
}

/**
 * Evaluate a YAML-defined condition expression against a record.
 *
 * @param {string} expr - The condition expression (e.g. "row.is_current !== true")
 * @param {object} record - The data record to evaluate against
 * @param {string} [prefix='row'] - Variable prefix used in the expression
 * @returns {boolean} Evaluation result. Returns false on error (fail-closed).
 */
export function evaluateCondition(expr, record, prefix) {
  if (!expr || typeof expr !== 'string') return true
  const trimmed = expr.trim()
  if (trimmed === 'true') return true
  if (trimmed === 'false') return false
  if (!record || typeof record !== 'object') return false

  prefix = prefix || 'row'

  try {
    // 命中编译缓存直接求值；编译失败返回 null 时走下面的原「逐次解析」路径
    const compiled = getCompiled(trimmed, prefix)
    if (compiled) return compiled(record)
    return evaluateUncached(trimmed, record, prefix)
  } catch (e) {
    console.error('[safeExpression] Evaluation failed for "' + trimmed + '", fail-closed:', e.message)
    return false
  }
}

export default evaluateCondition
