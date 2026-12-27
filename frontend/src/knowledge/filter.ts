import type { Experience, Metric } from '../domain'

function fold(input: string) {
  return input
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\s._,\-·，！？!?]/g, '')
    .replace(/≥/g, '>=')
    .replace(/(\d)元$/g, '$1')
}

function words(input: string) {
  return input.trim().split(/\s+/).map(fold).filter(Boolean)
}

// This is a browser-side catalog filter. It never claims to be the agent's RRF score.
function score(term: string, names: string[], documents: string) {
  let best = 0
  names.forEach((name, position) => {
    const bias = position < 2 ? 3 : 0
    if (name === term) best = Math.max(best, 12 + bias)
    else if (name.startsWith(term)) best = Math.max(best, 8 + bias)
    else if (name.includes(term)) best = Math.max(best, 5 + bias)
    else if (term.length >= 2 && name.length <= term.length + 5) {
      // Allow short, ordered abbreviations such as “复率” for “复购率”.
      let cursor = 0
      for (const char of name) if (char === term[cursor]) cursor++
      if (cursor === term.length) best = Math.max(best, 2 + bias)
    }
  })
  return best || Number(documents.includes(term))
}

export function filterMetrics(metrics: Metric[], input: string, category: string) {
  const terms = words(
    input.replace(/(?:怎么计算|如何计算|怎么算|的定义|的口径|是什么)[？?。 ]*$/, ''),
  )
  const results = metrics.filter((item) => !category || item.category === category)
  if (!terms.length) return results
  const matches = results
    .flatMap((item) => {
      const names = [item.title, item.id, ...item.aliases].map(fold)
      const documents = [item.category, item.definition, item.formula, item.pitfall, ...item.tables]
        .map(fold)
        .join('|')
      const parts = terms.map((term) => score(term, names, documents))
      if (!parts.every(Boolean)) return []
      const exact = names.includes(terms.join('')) ? 15 : 0
      return [{ item, rank: parts.reduce((sum, value) => sum + value, exact) }]
    })
    .sort((left, right) => right.rank - left.rank)
    .map(({ item }) => item)
  if (matches.length || !/^20\d\d年?\s+/.test(input)) return matches
  return filterMetrics(results, input.replace(/^20\d\d年?\s+/, ''), '')
}

export function filterMemories(items: Experience[], input: string, kind: string) {
  const terms = words(input)
  const eligible = items.filter((item) => !kind || item.kind === kind)
  if (!terms.length) return eligible
  const phrase = terms.join('')
  return eligible
    .flatMap((item) => {
      const fields = [item.question, item.note, item.sql].map(fold)
      if (!terms.every((term) => fields.some((field) => field.includes(term)))) return []
      // A phrase in a single note should outrank separate terms spread across the SQL and question.
      const rank = fields.includes(phrase)
        ? 2
        : Number(fields.some((field) => field.includes(phrase)))
      return [{ item, rank }]
    })
    .sort((left, right) => right.rank - left.rank)
    .map(({ item }) => item)
}
