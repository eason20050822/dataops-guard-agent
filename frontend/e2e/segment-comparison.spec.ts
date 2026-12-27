import { expect, test } from '@playwright/test'

test('region shares and channel levels have independent series and signed calendar changes', async ({
  page,
}) => {
  await page.goto('./#/ask?case=X19')
  const chart = page.getByRole('region', { name: '数据可视化' })
  await expect(chart.getByRole('heading')).toHaveText('退款率 · 区域对照')
  await expect(page.locator('.kpi-value')).toHaveText([
    '30.17%',
    '5.38%',
    '24.79个百分点',
    '31.37个百分点',
  ])
  await expect(page.locator('.bi-insights')).toContainText('2025-11')
  const first = chart.getByRole('button', { name: '华东退款率', exact: true })
  await first.click()
  await expect(first).toHaveAttribute('aria-pressed', 'false')
  await expect(chart.locator('.recharts-line-curve')).toHaveCount(1)
  await first.click()
  await chart.getByRole('button', { name: '表格视图' }).click()
  const rows = chart.locator('tbody tr')
  await expect(rows).toHaveCount(12)
  await expect(rows.nth(10).locator('td')).toHaveText(['2025-11', '40.00%', '8.63%'])
  await expect(rows.last().locator('td')).toHaveText(['2025-12', '30.17%', '5.38%'])
  await page.goto('./#/ask?case=X22')
  await expect(chart.getByRole('heading')).toHaveText('净 GMV · 渠道对照')
  await expect(page.locator('.kpi-value')).toHaveText([
    '¥345,254.54',
    '¥422,672.74',
    '¥77,418.20',
    '¥125,381.09',
  ])
  await expect(chart.locator('.bi-legend')).toContainText('自然净 GMV')
})

test('monthly dual comparison distinguishes two references in cards, tooltip, table and SQL', async ({
  page,
}) => {
  await page.goto('./#/ask?case=X20')
  const chart = page.getByRole('region', { name: '数据可视化' })
  await expect(chart.getByRole('heading')).toHaveText('净 GMV · 同比与环比')
  await expect(page.locator('.kpi-value')).toHaveText(['¥108,735.84', '-8.65%', '-4.62%'])
  await expect(page.locator('.metric-tile').nth(1)).toContainText('2024-11')
  await expect(page.locator('.metric-tile').nth(2)).toContainText('2025-10')
  await chart.locator('.bi-canvas').hover({ position: { x: 350, y: 95 } })
  const tip = chart.locator('.bi-tooltip')
  await expect(tip).toContainText('同比变化 · 2024-11')
  await expect(tip).toContainText('环比变化 · 2025-10')
  await expect(tip).toContainText('-8.65%')
  await expect(tip).toContainText('-4.62%')
  await chart.getByRole('button', { name: '表格视图' }).click()
  await expect(chart.locator('tbody tr td')).toHaveText([
    '2025-11',
    '108,735.84',
    '2024-11',
    '119,028.42',
    '-8.65%',
    '2025-10',
    '113,998.00',
    '-4.62%',
  ])
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  const sql = page.getByLabel('SQL 代码')
  await expect(sql).toContainText('同比基期')
  await expect(sql).toContainText('环比基期')
})

test('percentage point changes and both baselines remain distinct at phone width', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 850 })
  await page.goto('./#/ask?case=X21')
  const chart = page.getByRole('region', { name: '数据可视化' })
  await expect(chart.getByRole('heading')).toHaveText('退款率 · 同比与环比')
  await expect(page.locator('.kpi-value')).toHaveText(['35.34%', '30.13个百分点', '30.04个百分点'])
  const curves = chart.locator('.recharts-line-curve')
  await expect(curves).toHaveCount(2)
  expect(await curves.first().getAttribute('stroke')).not.toEqual(
    await curves.last().getAttribute('stroke'),
  )
  expect(await curves.first().getAttribute('stroke-dasharray')).not.toEqual(
    await curves.last().getAttribute('stroke-dasharray'),
  )
  await chart.getByRole('button', { name: '表格视图' }).click()
  await expect(chart.locator('tbody tr').last().locator('td')).toHaveText([
    '2025 Q4',
    '35.34%',
    '2024 Q4',
    '5.21%',
    '30.13',
    '2025 Q3',
    '5.30%',
    '30.04',
  ])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
