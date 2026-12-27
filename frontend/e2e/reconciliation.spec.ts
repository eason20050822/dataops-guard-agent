import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'

const chart = (page: Page) => page.getByRole('region', { name: '数据可视化' })
const selectView = (page: Page) => chart(page).getByLabel('切换分析维度')
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

async function expectSource(page: Page, name: string, rowCount?: number) {
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  const group = page.getByRole('group', { name: '查询分段' })
  await expect(group.getByRole('button')).toHaveCount(5)
  await expect(group.getByRole('button', { pressed: true })).toHaveText(name)
  if (rowCount) await expect(page.locator('.proof-count')).toHaveText('返回 ' + rowCount + ' 行')
}

test('the net waterfall uses signed cents and retains the two original SQL rows', async ({
  page,
}) => {
  await page.goto('./#/ask?case=A01')
  await button(page, '净额拆解').click()
  const bridge = chart(page).getByRole('group', { name: '净 GMV 变动瀑布图' })
  await expect(bridge.locator('.cash-head')).toContainText('−¥75,950.27')
  await expect(bridge.locator('.cash-full')).toHaveText([
    '¥458,087.80',
    '+¥107,651.23',
    '−¥183,601.50',
    '¥382,137.53',
  ])
  await bridge.getByRole('button', { name: /退款影响/ }).hover()
  await expect(bridge.locator('.cash-detail')).toContainText('上期退款 − 本期退款')
  await expect(bridge.locator('.cash-detail')).toContainText('−¥183,601.50')
  await bridge.getByRole('button', { name: /实付变动/ }).focus()
  await expect(bridge.locator('.cash-detail')).toContainText('本期实付 − 上期实付')
  await expect(bridge.locator('.cash-detail')).toContainText('+¥107,651.23')
  const download = page.waitForEvent('download')
  await button(page, '下载 CSV').click()
  const csv = await readFile(await (await download).path(), 'utf-8')
  expect(csv.trim().split(/\r?\n/)).toHaveLength(5)
  expect(csv).toContain('"退款影响","上期退款 − 本期退款","-183601.5","382137.53"')
  await button(page, '表格视图').click()
  await expect(chart(page).locator('tbody tr')).toHaveCount(4)
  await expectSource(page, '周期对比', 2)
  const selector = selectView(page)
  await selector.focus()
  await selector.press('ArrowDown')
  await expect(selector).toBeFocused()
  await expect(chart(page).locator('.peer-chart')).toBeVisible()
  await expectSource(page, '批次与商品')
  await selector.selectOption({ label: '逐月拆解' })
  await expect(chart(page).locator('.bi-canvas')).toBeVisible()
  await expectSource(page, '逐月拆解', 6)
})

test('same SKU and quarter expose rate denominators and switch back to raw order evidence', async ({
  page,
}) => {
  const errors: string[] = []
  page.on('pageerror', (err) => errors.push(err.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(msg.text())
  })
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('./#/ask?case=A01')
    await button(page, '净额拆解').click()
    const bounds = await chart(page)
      .locator('.cash-height b')
      .evaluateAll((items) => items.map((i) => i.scrollWidth - i.clientWidth))
    expect(Math.max(...bounds)).toBeLessThanOrEqual(1)
    await button(page, '查看分析与行动建议').click()
    const dialog = page.getByRole('dialog')
    const table = dialog.getByRole('table', { name: '同款同季订单对照' })
    await expect(table.locator('tbody tr').first().locator('td')).toHaveText([
      'E25Q4',
      '466',
      '433',
      '376',
      '10.83 天',
    ])
    await expect(table.locator('tbody tr').last().locator('td')).toHaveText([
      'N25Q4',
      '57',
      '1',
      '5',
      '3.42 天',
    ])
    await expect(dialog).toContainText('无法单独证明因果关系')
    await button(page, '查看对照图').click()
    const peer = chart(page).getByRole('group', { name: 'AX-17 同一季度两个批次对比' })
    await expect(peer.locator('.peer-pair strong')).toHaveText(['+71.92', '+91.17'])
    await expect(peer.locator('.peer-mark b')).toHaveText(['80.69%', '8.77%', '92.92%', '1.75%'])
    await expect(peer).toContainText('376 / 466 单')
    await expect(peer).toContainText('1 / 57 单')
    await expect(peer.locator('.peer-foot')).toContainText('E25Q4 减 N25Q4')
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await button(page, '放大查看').click()
    await expect(dialog.locator('.peer-pair')).toHaveCount(2)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await button(page, '表格视图').click()
    await expect(chart(page).locator('tbody tr')).toHaveCount(2)
    await expectSource(page, '批次与商品')
    await page.goto('./#/ask?case=A05')
    await expect(selectView(page).locator('option', { hasText: '同款对照' })).toHaveCount(0)
    await button(page, '查看分析与行动建议').click()
    await expect(dialog.locator('.peer-dialog')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await button(page, '净额拆解').click()
    await expect(chart(page).locator('.cash-full').nth(2)).toHaveText('+¥1,122.43')
  }
  expect(errors).toEqual([])
})
