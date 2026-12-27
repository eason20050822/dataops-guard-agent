import { readFile } from 'node:fs/promises'
import { test, expect, type Page } from '@playwright/test'

const panel = (page: Page) => page.getByRole('region', { name: '数据可视化' })

for (const sample of [
  {
    id: 'X11',
    count: 6,
    prior: '2025-06',
    current: '2025-10',
    delta: '16.71%',
    label: '较基期',
    width: 1440,
  },
  {
    id: 'X12',
    count: 32,
    prior: '2025-10-30',
    current: '2025-11-15',
    delta: '35.21%',
    label: '较上月同期',
    width: 390,
  },
]) {
  test(
    'nonadjacent reference windows break the lines without adding artificial rows to ' + sample.id,
    async ({ page }) => {
      await page.setViewportSize({ width: sample.width, height: 920 })
      await page.goto('./#/ask?case=' + sample.id)
      const view = panel(page)
      const card = page.locator('.metric-tile').first()
      await expect(card.locator('.kpi-ref')).toHaveText(sample.label)
      await expect(card.locator('.kpi-delta')).toContainText(sample.delta)
      await expect(view.locator('.timeline-break')).toContainText(
        sample.prior + ' 与 ' + sample.current,
      )
      const lines = view.locator('.recharts-area-curve,.recharts-line-curve')
      await expect(lines).toHaveCount(3)
      for (const curve of await lines.all()) {
        await expect(curve).toHaveAttribute('d', /^M[^M]+M[^M]+$/)
      }
      const spark = card.locator('.kpi-spark path[fill="none"]')
      await expect(spark).toHaveAttribute('d', /^M[^M]+M[^M]+$/)
      await expect(view.locator('.bi-canvas')).toHaveAccessibleName(
        new RegExp('共 ' + sample.count + ' 组数据'),
      )
      await view.getByRole('button', { name: '表格视图' }).click()
      await expect(view.locator('.timeline-break')).toHaveCount(0)
      await expect(view.locator('tbody tr')).toHaveCount(sample.count)
      const file = page.waitForEvent('download')
      await view.getByRole('button', { name: '下载 CSV' }).click()
      const csv = await readFile(await (await file).path(), 'utf8')
      const rows = csv.trim().split(/\r?\n/)
      expect(rows).toHaveLength(sample.count + 1)
      expect(rows[sample.count / 2]).toContain(sample.prior)
      expect(rows[sample.count / 2 + 1]).toContain(sample.current)
      expect(csv).not.toContain('…')
      await page.getByRole('button', { name: '净额拆解', exact: true }).click()
      await expect(view.getByRole('button', { name: /基期净额/ })).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        sample.width,
      )
    },
  )
}

test('order count uses order contributions instead of currency and links three statements', async ({
  page,
}) => {
  await page.goto('./#/ask?case=X13')
  const view = panel(page)
  const pick = view.getByLabel('切换分析维度')
  await expect(page.locator('.bi-insights')).toContainText('+77 单')
  await expect(view.getByRole('heading')).toHaveText('支付订单数 · 环比对照')
  await expect(page.getByRole('button', { name: '净额拆解', exact: true })).toHaveCount(0)
  await pick.selectOption({ label: '渠道贡献' })
  await expect(view.locator('.bi-legend')).toContainText('订单数变化')
  await view.getByRole('button', { name: '表格视图' }).click()
  const changes = await view.locator('tbody tr td:nth-child(4)').allTextContents()
  expect(changes).toHaveLength(4)
  expect(changes.map(Number).reduce((a, b) => a + b, 0)).toBe(77)
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  const statements = page.getByRole('group', { name: '查询分段' })
  await expect(statements.getByRole('button')).toHaveCount(3)
  await expect(statements.getByRole('button', { pressed: true })).toHaveText('渠道贡献')
  await pick.selectOption({ label: '逐月拆解' })
  await expect(view.getByRole('heading')).toHaveText('支付订单数趋势')
  await expect(view.locator('.bi-legend')).toContainText('支付订单数')
  await expect(statements.getByRole('button', { pressed: true })).toHaveText('逐月拆解')
})
