/**
 * GS1 条码解析（纯函数）。
 *
 * 支持括号可读形式 `(01)...` 与原始 FNC1 形式（分隔符 `\x1D`）；
 * 仅识别 AI 00/01/10/17/21/30，未识别到任一 AI 返回 null。
 * 不做校验位强校验，字段保留原始字符串。
 */

const GS = '\x1D'

/** AI → 结果字段与定长；length = 0 表示变长（以 FNC1 或结尾分隔）。 */
const AI_TABLE = {
  '00': { key: 'sscc', length: 18 },
  '01': { key: 'gtin', length: 14 },
  '10': { key: 'batch', length: 0 },
  '17': { key: 'expiry', length: 6 },
  '21': { key: 'serial', length: 0 },
  '30': { key: 'qty', length: 0 }
}

function parseBracketed(text) {
  const result = {}
  const re = /\((\d{2})\)([^()]*)/g
  let match = re.exec(text)
  while (match) {
    const def = AI_TABLE[match[1]]
    if (def && match[2]) result[def.key] = match[2]
    match = re.exec(text)
  }
  return result
}

function parseRaw(text) {
  const result = {}
  let index = 0
  while (index < text.length) {
    if (text[index] === GS) {
      index += 1
      continue
    }
    const ai = text.slice(index, index + 2)
    const def = AI_TABLE[ai]
    if (!def) break
    index += 2
    let content = ''
    if (def.length > 0) {
      content = text.slice(index, index + def.length)
      index += def.length
    } else {
      const end = text.indexOf(GS, index)
      content = end === -1 ? text.slice(index) : text.slice(index, end)
      index = end === -1 ? text.length : end + 1
    }
    if (content) result[def.key] = content
  }
  return result
}

/**
 * @param {string} value 原始扫码值
 * @param {{gtin?:string,batch?:string,expiry?:string,serial?:string,qty?:string,sscc?:string}|null}
 */
export function parseGs1(value) {
  if (typeof value !== 'string') return null
  const text = value.trim()
  if (!text) return null
  const result = text.includes('(') ? parseBracketed(text) : parseRaw(text)
  return Object.keys(result).length ? result : null
}