import { test, expect, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'

function observe(page: Page) {
  const issues: string[] = []
  page.on('pageerror', (e) => issues.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error' || /width\(-1\)|height\(-1\)/.test(m.text())) issues.push(m.text())
  })
  page.on('request', (req) => {
    if (!req.url().startsWith(new URL(page.url()).origin) && req.url().includes('/api/'))
      issues.push('Unexpected request to ' + req.url())
  })
  return issues
}

test('first-party static replay, five stages and order-level drill evidence', async ({
  page,
  context,
}) => {
  const errors = observe(page)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto('/#/ask')
  await expect(page.locator('.kpi-value').first()).toHaveText('¥382,137.53')
  await expect(page.locator('.proof-track li')).toHaveCount(5)
  await expect(page.locator('.bi-canvas .recharts-surface')).toBeVisible()
  await page.getByRole('button', { name: '回放分析' }).click()
  await expect(page.getByRole('status', { name: '分析进度' })).toContainText('正在回放')
  await expect(page.locator('.bi-canvas')).toBeVisible()
  await page.getByRole('button', { name: '查看分析与行动建议' }).click()
  await expect(page.getByRole('dialog')).toContainText('E25Q4')
  await expect(page.getByRole('dialog')).toContainText('无法单独证明因果关系')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: /批次.*AX-17/ }).click()
  await expect(page.locator('.data-grid tbody tr').first()).toContainText('E25Q4')
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  await expect(
    page.getByRole('group', { name: '查询分段' }).getByRole('button', { name: '批次与商品' }),
  ).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('pre[aria-label="SQL 代码"]')).toContainText('batch_no')
  await page.getByRole('button', { name: '复制原文' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('ROW_NUMBER()')
  await page.getByRole('tab', { name: '业务口径' }).click()
  await expect(page.locator('.proof-metric').first()).toContainText('净 GMV')
  await page.getByRole('tab', { name: '执行轨迹' }).click()
  const select = page.getByLabel('切换分析维度')
  await select.selectOption({ label: '退款原因' })
  await expect(page.locator('.bi-donut .recharts-surface')).toBeVisible()
  await page.getByRole('button', { name: '表格视图' }).click()
  await expect(page.locator('.data-grid tbody tr')).toHaveCount(4)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载 CSV' }).click()
  const file = await download
  const target = test.info().outputPath('refund.csv')
  await file.saveAs(target)
  const contents = await readFile(target, 'utf8')
  expect(contents).toContain('履约延迟')
  expect(contents).toContain('186202.17')
  await page.getByRole('button', { name: '放大查看' }).click()
  await expect(page.getByRole('dialog').locator('table')).toBeVisible()
  await page.keyboard.press('Escape')
  expect(errors).toEqual([])
})

test('six presets match their recordings, custom questions are never fabricated', async ({
  page,
}) => {
  const errors = observe(page)
  const demo = JSON.parse(await readFile(resolve('public/data/demo.json'), 'utf8'))
  await page.goto('/')
  for (const sample of demo.examples) {
    await page
      .locator('.ask-prompts')
      .getByRole('button', { name: sample.title, exact: true })
      .click()
    await expect(page.getByLabel('输入经营问题')).toHaveValue(sample.question)
    await expect(page.locator('.result-pair')).toBeVisible()
    await expect(page.locator('.proof-track li')).toHaveCount(5)
    const selector = sample.run.analysis.chart.type === 'pie' ? '.bi-donut' : '.bi-canvas'
    await expect(page.locator(selector + ' .recharts-surface')).toBeVisible()
    await page.getByRole('button', { name: '表格视图' }).click()
    const rows = sample.run.drills.at(-1)?.rows ?? sample.run.rows
    await expect(page.locator('.data-grid tbody tr')).toHaveCount(rows.length)
  }
  const box = page.getByLabel('输入经营问题')
  await box.fill('2029 年没有录入的问题')
  await box.press('Enter')
  await expect(page.getByRole('alert')).toContainText('尚未收录')
  await expect(page.locator('.result-pair')).toHaveCount(0)
  await page.getByRole('button', { name: '选择示例' }).click()
  await page.getByLabel('搜索示例').fill('M07')
  await page.locator('.example-scroll button').first().click()
  await expect(page.locator('.result-pair')).toBeVisible()
  expect(errors).toEqual([])
})

test('replay notes persist only in this browser and retain the original SQL', async ({ page }) => {
  const errors = observe(page)
  await page.goto('/#/ask')
  await page.getByRole('button', { name: '纠偏', exact: true }).click()
  await expect(page.getByLabel('修订只读 SQL')).toHaveCount(0)
  await page.getByLabel('口径说明').fill('用下单日核对退款，检查末期订单覆盖。')
  await page.getByRole('button', { name: '保存纠偏' }).click()
  await expect(page.getByRole('button', { name: '已存入记忆' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('button', { name: '已存入记忆' })).toBeVisible()
  await page.goto('/#/knowledge?tab=memory')
  await expect(page.getByText('用下单日核对退款，检查末期订单覆盖。', { exact: false })).toBeVisible()
  expect(errors).toEqual([])
})

test('narrow viewports keep chart and tabs usable', async ({ page }) => {
  const errors = observe(page)
  for (const width of [320, 390, 768, 1024, 1280, 1600]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/#/ask')
    await expect(page.locator('.proof-track')).toBeVisible()
    await page.getByRole('tab', { name: 'SQL 审计' }).click()
    await expect(page.locator('pre[aria-label="SQL 代码"]')).toBeVisible()
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      String(width),
    ).toBe(true)
    await page.getByRole('tab', { name: '执行轨迹' }).click()
  }
  expect(errors).toEqual([])
})
