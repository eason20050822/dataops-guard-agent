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

test('a rolling pair keeps its zero days, challenges the assumed direction and shows the refund horizon', async ({
  page,
}) => {
  await page.goto('./#/ask?case=X09')
  const panel = page.getByRole('region', { name: '数据可视化' })
  await expect(panel.getByLabel('切换分析维度').locator('option:checked')).toHaveText('逐日拆解')
  await expect(page.locator('.premise-note')).toContainText('实际上升')
  await expect(page.locator('.bi-insights')).toContainText('不足 11 天')
  await expect(page.locator('.bi-insights')).toContainText('58.60%')
  await panel.getByRole('button', { name: '表格视图' }).click()
  const rows = panel.locator('tbody tr')
  await expect(rows).toHaveCount(14)
  await expect(rows.first().locator('td').first()).toHaveText('2025-12-18')
  await expect(rows.last().locator('td').first()).toHaveText('2025-12-31')
  const nets = (await rows.locator('td:nth-child(4)').allTextContents()).map((v) =>
    Math.round(Number(v.replaceAll(',', '')) * 100),
  )
  expect(nets.slice(0, 7).reduce((a, b) => a + b)).toBe(2495220)
  expect(nets.slice(7).reduce((a, b) => a + b)).toBe(3957310)
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  await expect(
    page.getByRole('group', { name: '查询分段' }).getByRole('button', { pressed: true }),
  ).toHaveText('逐日拆解')
  await page.goto('./#/ask?case=X10')
  await expect(page.locator('.bi-insights')).toContainText('117 单')
  await expect(page.locator('.premise-note')).toHaveCount(0)
  await expect(panel.getByLabel('切换分析维度')).toHaveCount(0)
})

for (const group of [0, 1])
  test(
    'supplementary replays match approved runs on narrow screens, part ' + (group + 1),
    async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 850 })
      const data = page.waitForResponse((resp) => resp.url().endsWith('/data/library.json'))
      await page.goto('./#/ask')
      const examples: Example[] = await (await data).json()
      const extra = examples.filter((e) => /^X\d+$/.test(e.id))
      expect(extra.map((item) => item.id)).toEqual(
        Array.from({ length: 22 }, (_, i) => 'X' + String(i + 1).padStart(2, '0')),
      )
      for (const example of extra.filter((_, idx) => idx % 2 === group)) {
        await page.getByRole('button', { name: '示例问题', exact: true }).click()
        const library = page.getByRole('dialog', { name: '示例问题库' })
        await library.getByRole('searchbox').fill(example.id)
        await library.locator('.example-scroll button').click()
        await expect(page.getByRole('textbox', { name: '输入经营问题' })).toHaveValue(
          example.question,
        )
        await expect(page.locator('.bi-insights')).toBeVisible()
        await expect(page.locator('.kpi-value').first()).toBeVisible()
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
          320,
        )
        await page.getByRole('tab', { name: 'SQL 审计' }).click()
        if (example.run.drills.length)
          await page
            .getByRole('group', { name: '查询分段' })
            .getByRole('button', { name: '周期对比' })
            .click()
        const raw = page.getByRole('button', { name: '查看原文' })
        if (await raw.isVisible()) await raw.click()
        await expect(page.locator('pre[aria-label="SQL 代码"]')).toHaveText(example.run.sql)
      }
    },
  )
