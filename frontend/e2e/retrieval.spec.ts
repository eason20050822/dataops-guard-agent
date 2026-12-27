import { expect, test, type Locator, type Page } from '@playwright/test'
import type { Report, RetrievalMethod, RetrievalProbe } from '../src/domain'

const methods: [RetrievalMethod, string][] = [
  ['bm25', 'BM25'],
  ['cosine', '余弦'],
  ['rrf', 'RRF'],
  ['previous', '旧版'],
  ['full', '新版'],
]

async function visit(page: Page) {
  const response = page.waitForResponse((res) =>
    new URL(res.url()).pathname.endsWith('/data/eval.json'),
  )
  await page.goto('./#/eval')
  const report: Report = await (await response).json()
  const panel = page.getByRole('region', { name: '独立口径检索' })
  const button = panel.getByRole('button', { name: '检索明细' })
  await expect(button).toHaveAttribute('aria-expanded', 'false')
  return { panel, button, experiment: report.retrieval! }
}

async function verifyTable(panel: Locator, probe: RetrievalProbe) {
  const table = panel.getByRole('table', { name: '五种检索方式的命中情况' })
  for (const [key, title] of methods) {
    const row = table.getByRole('row').filter({ hasText: title })
    const ranks = probe.cases.map((item) => item.rank[key])
    const mrr = ranks.reduce<number>((sum, rank) => sum + (rank ? 1 / rank : 0), 0) / probe.total
    await expect(row.getByRole('cell')).toHaveText([
      ranks.filter((r) => r === 1).length + ' / ' + probe.total,
      ranks.filter((r) => r !== null && r <= 3).length + ' / ' + probe.total,
      mrr.toFixed(4),
    ])
  }
}

test('retrieval keeps unseen questions apart from tuning and displays true ranks and candidates', async ({
  page,
}) => {
  const { panel, button, experiment } = await visit(page)
  const { holdout, development, titles } = experiment
  const summary = panel.locator('header')
  await expect(summary).toContainText('保留集')
  await expect(summary).toContainText('不计入 EX')
  for (const key of ['previous', 'full'] as const) {
    await expect(summary).toContainText(holdout.methods[key].top1.passed + ' / ' + holdout.total)
  }
  await button.press('Enter')
  await verifyTable(panel, holdout)
  const picker = panel.getByRole('combobox', { name: '选择检索题' })
  const misses = holdout.cases.filter((item) => item.rank.full === null || item.rank.full > 3)
  expect(misses.map(({ id }) => id)).toEqual(holdout.methods.full.misses)
  await expect(picker.locator('option')).toHaveCount(misses.length)
  const next = panel.getByRole('button', { name: '下一道检索题' })
  await expect(panel.getByRole('button', { name: '上一道检索题' })).toBeDisabled()
  for (const [index, item] of misses.entries()) {
    if (index) await next.click()
    await expect(picker).toHaveValue(item.id)
    await expect(panel.getByRole('status')).toContainText(item.question)
    await expect(panel.getByRole('status')).toContainText(titles[item.target])
    for (const [key, title] of methods) {
      const list = panel.getByRole('list', { name: title + '前三候选' })
      await expect(list.getByRole('listitem')).toHaveText(item.top3[key].map((id) => titles[id]))
      await expect(list.locator('..')).toContainText(
        item.rank[key] === null ? '未召回' : '第 ' + item.rank[key] + ' 位',
      )
    }
  }
  await expect(next).toBeDisabled()
  await panel.getByRole('button', { name: /^未排首位/ }).click()
  await expect(picker.locator('option')).toHaveCount(holdout.total - holdout.methods.full.top1.passed)
  await panel.getByRole('button', { name: /^全部/ }).click()
  await expect(picker.locator('option')).toHaveCount(holdout.total)
  const success = holdout.cases.find((item) => item.rank.full === 1)!
  await picker.selectOption(success.id)
  await expect(panel.getByRole('list', { name: '新版前三候选' }).locator('.rg-target')).toHaveText(
    titles[success.target],
  )
  await panel.getByRole('button', { name: '开发集' }).click()
  await expect(summary).toContainText('开发集')
  await verifyTable(panel, development)
  await expect(panel).toContainText(development.sha256.slice(0, 12))
  await panel.getByRole('button', { name: '收起明细' }).click()
  await expect(panel.getByRole('table')).toHaveCount(0)
  await expect(summary).toContainText('保留集')
})

test('retrieval selectors and full candidate titles fit narrow viewports', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 690 })
  const { panel, button, experiment } = await visit(page)
  await button.click()
  await panel.getByRole('button', { name: /^全部/ }).click()
  const picker = panel.getByRole('combobox', { name: '选择检索题' })
  const firstId = experiment.holdout.cases[0].id
  await picker.focus()
  await picker.press('ArrowDown')
  await expect(picker).toHaveValue(experiment.holdout.cases[1].id)
  await panel.getByRole('button', { name: '上一道检索题' }).click()
  await expect(picker).toHaveValue(firstId)
  for (const width of [320, 360, 390, 760, 1024, 1280]) {
    await page.setViewportSize({ width, height: 844 })
    await expect
      .poll(() =>
        panel.evaluate((root) =>
          Math.max(
            ...[
              root,
              ...root.querySelectorAll('header,dl,.rg-methods,.rg-picker,.rg-question,ol'),
            ].map((el) => el.scrollWidth - el.clientWidth),
          ),
        ),
      )
      .toBeLessThanOrEqual(1)
  }
})
