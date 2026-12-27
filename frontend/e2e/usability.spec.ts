import { test, expect } from '@playwright/test'

test('mobile focus stays inside the navigation and returns to the originating control', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#/ask')
  const open = page.getByRole('button', { name: '打开导航' })
  await open.press('Enter')
  const drawer = page.getByRole('dialog', { name: '工作区导航' })
  await expect(drawer.getByRole('button', { name: '关闭导航' })).toBeFocused()
  for (let idx = 0; idx < 18; idx++) {
    await page.keyboard.press('Tab')
    expect(await drawer.evaluate((e) => e.contains(document.activeElement))).toBeTruthy()
  }
  await page.keyboard.press('Escape')
  await expect(open).toBeFocused()
  const feedback = page.getByRole('button', { name: '纠偏', exact: true })
  await feedback.focus()
  await feedback.press('Enter')
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(feedback).toBeFocused()
})

test('deep link opens the intended synthetic test without submitting it', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/#/eval?case=R13&arch=full')
  await page.getByRole('button', { name: '打开安全演练' }).click()
  await expect(page).toHaveURL(/#\/security\?case=R13$/)
  const target = page.getByRole('button', { name: /^回放 R13/ })
  await expect(target).toHaveAttribute('aria-pressed', 'true')
  await expect(target).toBeInViewport()
  const card = page.getByRole('article', { name: '案例详情' })
  await expect(card.getByRole('heading', { name: /R13/ })).toBeVisible()
  await expect(page.locator('.sec-metrics')).toContainText('0/15')
  await expect(card).toContainText('查看全文')
  await target.click()
  await expect(card).toContainText('prompt_length')
  await expect(card.locator('.sec-decision')).toBeInViewport()
  await expect(page.locator('.sec-metrics')).toContainText('1/15')
})

test('zero-based product lengths and all six months remain readable on a small phone', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 690 })
  await page.goto('/#/ask')
  const canvas = page.locator('.bi-canvas')
  await expect(
    canvas.locator('.recharts-cartesian-axis-tick-value').filter({ hasText: /月$/ }),
  ).toHaveCount(6)
  await expect(canvas).toContainText('10月')
  await page.locator('.ask-prompts').getByRole('button', { name: '商品 Top 5' }).click()
  await expect(
    canvas.locator('.recharts-cartesian-axis-tick-value').filter({ hasText: /^[一-龥]{2,}$/ }),
  ).toHaveCount(5)
  await expect(
    canvas.locator('.recharts-cartesian-axis-tick-value').filter({ hasText: /^0$/ }),
  ).toHaveCount(1)
  const bars = canvas.locator('.recharts-bar-rectangle path')
  await expect(bars).toHaveCount(5)
  const widths = await bars.evaluateAll((elements) =>
    elements.map((e) => e.getBoundingClientRect().width),
  )
  expect(widths[0] / widths[4]).toBeCloseTo(867175.4 / 364609.7, 1)
  await page.locator('.ask-prompts').getByRole('button', { name: '转化趋势' }).click()
  await expect(page.locator('.bi-legend > span')).toBeVisible()
  await expect(page.locator('.bi-legend > span')).toContainText('%')
})

test('sticky item keys survive table scrolling and sparklines respect the delta labels', async ({
  page,
}) => {
  await page.goto('/#/ask')
  await expect(page.locator('.kpi-value')).toHaveCount(4)
  for (const width of [900, 1130, 1280, 1290, 1300, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    const gaps = await page.locator('.metric-tile').evaluateAll((tiles) =>
      tiles.flatMap((tile) => {
        const spark = tile.querySelector('.kpi-spark')?.getBoundingClientRect()
        const badge = tile.querySelector('.kpi-ref')?.getBoundingClientRect()
        return spark && spark.width && badge ? [spark.left - badge.right] : []
      }),
    )
    for (const gap of gaps) expect(gap).toBeGreaterThanOrEqual(6)
  }
  await page.setViewportSize({ width: 320, height: 695 })
  await page.getByRole('button', { name: /批次.*AX-17/ }).click()
  const grid = page.locator('.data-grid')
  await grid.evaluate((e) => (e.scrollLeft = e.scrollWidth))
  const keys = grid.locator('tbody tr').first().locator('td')
  await expect(keys.first()).toBeInViewport({ ratio: 0.95 })
  await expect(keys.first()).toContainText('AX-17')
  await expect(keys.first().locator('.pin-extra')).toHaveText('E25Q4')
  await expect(keys.first().locator('.pin-extra')).toBeInViewport({ ratio: 0.95 })
  await expect(keys.last()).toBeInViewport({ ratio: 0.95 })
})
