import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import type { Example } from '../src/domain'

test('changing the case in-place switches calendar comparisons and their real source table', async ({
  page,
}) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  await page.goto('./#/ask?case=X01')
  const panel = page.getByRole('region', { name: '数据可视化' })
  await expect(panel.getByRole('heading')).toHaveText('净 GMV · 同比对照')
  await expect(panel.locator('.bi-legend')).toContainText('同期净 GMV')
  await panel.locator('.bi-canvas').hover({ position: { x: 360, y: 95 } })
  const tip = panel.locator('.bi-tooltip')
  await expect(tip).toContainText(/2025-\d\d 对照 2024-\d\d/)
  await expect(tip).toContainText('同比变化')
  await panel.getByRole('button', { name: '表格视图' }).click()
  await expect(panel.locator('tbody tr')).toHaveCount(12)
  await expect(panel.locator('tbody tr').last().locator('td')).toHaveText([
    '2025-12',
    '137,222.79',
    '2024-12',
    '166,094.54',
    '-17.38%',
  ])
  const download = page.waitForEvent('download')
  await panel.getByRole('button', { name: '下载 CSV' }).click()
  const file = await download
  const csv = await readFile(await file.path(), 'utf-8')
  expect(csv.trim().split(/\r?\n/)).toHaveLength(13)
  expect(csv).toContain('"2025-12","137222.79","2024-12","166094.54","-17.38"')
  await page.goto('./#/ask?case=X02')
  await expect(panel.getByRole('heading')).toHaveText('退款率 · 同比对照')
  await expect(page.locator('.bi-insights')).toContainText('30.13 个百分点')
  await panel.getByRole('button', { name: '表格视图' }).click()
  await expect(panel.locator('tbody tr').last().locator('td')).toHaveText([
    '2025 Q4',
    '35.34%',
    '2024 Q4',
    '5.21%',
    '30.13',
  ])
  await page.goto('./#/ask?case=X06')
  await expect(page.locator('.bi-insights')).toContainText('部分时段')
  await panel.getByRole('button', { name: '表格视图' }).click()
  await expect(panel.locator('tbody tr').last().locator('td')).toHaveText([
    '2025 Q4',
    '39.80%',
    '—',
    '—',
    '—',
  ])
  expect(errors).toEqual([])
})

test('all supplementary replays are searchable and match their local approved runs on narrow screens', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 850 })
  const data = page.waitForResponse((resp) => resp.url().endsWith('/data/library.json'))
  await page.goto('./#/ask')
  const examples: Example[] = await (await data).json()
  const extra = examples.filter((e) => /^X\d+$/.test(e.id))
  expect(extra.length).toBeGreaterThanOrEqual(8)
  for (const example of extra) {
    await page.getByRole('button', { name: '示例问题', exact: true }).click()
    const library = page.getByRole('dialog', { name: '示例问题库' })
    await library.getByRole('searchbox').fill(example.id)
    await library.locator('.example-scroll button').click()
    await expect(page.getByRole('textbox', { name: '输入经营问题' })).toHaveValue(example.question)
    await expect(page.locator('.bi-insights')).toBeVisible()
    await expect(page.locator('.kpi-value').first()).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
    await page.getByRole('tab', { name: 'SQL 审计' }).click()
    const raw = page.getByRole('button', { name: '查看原文' })
    if (await raw.isVisible()) await raw.click()
    await expect(page.locator('pre[aria-label="SQL 代码"]')).toHaveText(example.run.sql)
  }
})
