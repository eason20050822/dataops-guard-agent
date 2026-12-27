import { expect, test } from '@playwright/test'

const port = Number(process.env.DATAOPS_E2E_PORT || 8087)
const api = 'http://127.0.0.1:' + port + '/api'
const cases = [
  ['C01', '每人只计仓内首笔支付', '476.29', '计入本期首购买家的全部支付', '478.83'],
  ['C02', '保留未退款和部分退款订单', '102,458.33', '只计部分退款订单', '2,008.45'],
  ['C03', '只计登记为履约延迟的退款', '186,202.17', '对照全部登记原因', '90.76%'],
]

for (const [id, firstLabel, first, secondLabel, second] of cases) {
  test(id + ' replays both scoped answers from the keyboard without a server', async ({ page }) => {
    const problems: string[] = []
    page.on('pageerror', (e) => problems.push(e.message))
    page.on('console', (m) => {
      if (m.type() === 'error') problems.push(m.text())
    })
    page.on('request', (r) => {
      if (new URL(r.url()).pathname.startsWith('/api/')) problems.push(r.url())
    })
    await page.goto('/#/ask?case=' + id)
    for (const [label, value, width] of [
      [firstLabel, first, 1440],
      [secondLabel, second, 320],
    ] as const) {
      await page.setViewportSize({ width, height: 850 })
      if (width === 320) await page.reload()
      const options = page.getByRole('group', { name: '选择业务口径' })
      await expect(options.getByRole('button')).toHaveCount(2)
      await expect(page.getByRole('heading', { name: '需要补充口径' })).toBeVisible()
      await expect(page.getByRole('tab', { name: /SQL 审计/ })).toContainText('0')
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBe(true)
      const choice = options.getByRole('button', { name: new RegExp(label) })
      const question = await choice.locator('span').innerText()
      await choice.focus()
      await page.keyboard.press('Enter')
      await expect(page.getByRole('heading', { name: '查询结果', exact: true }).first()).toBeFocused()
      await expect(page.getByRole('textbox', { name: '输入经营问题' })).toHaveValue(question)
      await expect(page.locator('.bi-insights')).toContainText(value)
      await expect(options).toHaveCount(0)
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBe(true)
    }
    expect(problems).toEqual([])
  })
}

test('live scope selection preserves approval and builds a new plan before execution', async ({
  page,
}) => {
  await page.goto('/?live=1&port=' + port + '#/ask')
  await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
  await page.getByRole('button', { name: '运行设置' }).click()
  const dialog = page.getByRole('dialog', { name: '运行设置' })
  await dialog.getByRole('switch', { name: '执行前人工确认' }).click()
  await dialog.getByRole('button', { name: '完成' }).click()
  const input = page.getByRole('textbox', { name: '输入经营问题' })
  await input.fill('2025 年 12 月华北非全额退款订单的实付额')
  await input.press('Enter')
  const options = page.getByRole('group', { name: '选择业务口径' })
  await expect(options).toContainText('当前运行设置')
  await expect(page.getByRole('button', { name: '纠偏', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '确认执行' })).toHaveCount(0)
  const request = page.waitForRequest((r) => r.url() === api + '/ask/stream' && r.method() === 'POST')
  await options.getByRole('button', { name: /只计部分退款订单/ }).click()
  expect((await request).postDataJSON()).toMatchObject({
    confirm: true,
    question: '2025 年 12 月华北仅部分退款订单的实付额',
  })
  await expect(page.getByRole('heading', { name: '待确认查询' })).toBeFocused()
  await expect(page.getByText(/2,008\.45/)).toHaveCount(0)
  await page.getByRole('button', { name: '查看原文' }).click()
  const code = page.getByLabel('SQL 代码')
  await expect(code).toContainText('r.amount > 0')
  await expect(code).toContainText('r.amount < o.paid_amount')
  await expect(code).toContainText('华北')
  await page.getByRole('button', { name: '确认执行' }).click()
  await expect(page.locator('.bi-insights')).toContainText('2,008.45')
  await expect(page.getByRole('button', { name: '纠偏', exact: true })).toBeVisible()
  await expect(page.locator('.bi-insights')).toContainText('退款仅计至 2025-12-31')
})
