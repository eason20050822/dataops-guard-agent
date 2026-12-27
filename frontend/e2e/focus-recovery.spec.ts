import { expect, test, type Locator, type Page } from '@playwright/test'

// Follow the actual keyboard sequence. Locator.focus() could hide a missing tab stop.
async function tabTo(page: Page, target: Locator) {
  await expect(target).toBeVisible()
  for (let i = 0; i < 60; i++) {
    if (await target.evaluate((node) => node === document.activeElement)) break
    await page.keyboard.press('Tab')
  }
  await expect(target).toBeFocused()
  await expect(target).toBeInViewport()
}

for (const viewport of [
  { width: 320, height: 690 },
  { width: 640, height: 360 },
  { width: 1440, height: 900 },
]) {
  test.describe('Keyboard recovery at ' + viewport.width + 'px', () => {
    test.use({ viewport })

    test('Escape returns to the chart expander after changing the enlarged view', async ({
      page,
    }) => {
      await page.goto('./#/ask')
      const expand = page.getByRole('button', { name: '放大查看' })
      await tabTo(page, expand)
      await page.keyboard.press('Enter')
      const dialog = page.getByRole('dialog')
      await expect(dialog.getByRole('button', { name: '关闭' })).toBeFocused()
      await expect(dialog.getByRole('button', { name: '放大查看' })).toHaveCount(0)
      await tabTo(page, dialog.getByRole('button', { name: '表格视图' }))
      await page.keyboard.press('Enter')
      await expect(dialog.getByRole('table')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(dialog).toHaveCount(0)
      await expect(expand).toBeFocused()
      await expect(expand).toBeInViewport()
      await expect(page.getByRole('button', { name: '表格视图' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      await page.keyboard.press('Shift+Tab')
      await expect(page.getByRole('button', { name: '下载 CSV' })).toBeFocused()
    })

    test('insight links move focus into the requested chart, including a repeated view', async ({
      page,
    }) => {
      await page.goto('./#/ask')
      const picker = page.getByRole('combobox', { name: '切换分析维度' })
      const panel = page.getByRole('region', { name: '数据可视化' })
      const table = panel.getByRole('button', { name: '表格视图' })
      await tabTo(page, page.getByRole('button', { name: '查看分析与行动建议' }))
      await page.keyboard.press('Enter')
      await tabTo(page, page.getByRole('dialog').getByRole('button', { name: '查看对照图' }))
      await page.keyboard.press('Enter')
      await expect(page.getByRole('dialog')).toHaveCount(0)
      await expect(picker).toBeFocused()
      await expect(picker).toBeInViewport({ ratio: 0.9 })
      await expect(picker.locator('option:checked')).toHaveText('同款对照')
      await expect(panel.locator('.peer-chart')).toBeVisible()
      for (const repeated of [false, true]) {
        if (repeated) {
          await tabTo(page, table)
          await page.keyboard.press('Enter')
          await expect(panel.getByRole('table')).toBeVisible()
        }
        await tabTo(page, page.getByRole('button', { name: '净额拆解', exact: true }))
        await page.keyboard.press('Enter')
        await expect(picker).toBeFocused()
        await expect(picker).toBeInViewport({ ratio: 0.9 })
        await expect(picker.locator('option:checked')).toHaveText('净额拆解')
        await expect(panel.locator('.cash-bridge')).toBeVisible()
        await page.keyboard.press('Tab')
        await expect(panel.getByRole('button', { name: '图表视图', pressed: true })).toBeFocused()
      }
    })

    test('following a foreign key keeps the destination table in keyboard order', async ({
      page,
    }) => {
      await page.goto('./#/knowledge?tab=schema')
      const details = page.getByRole('article', { name: '数据表详情' })
      await expect(details.getByRole('heading', { level: 2 })).toContainText('orders')
      await tabTo(page, details.getByRole('button', { name: 'users.user_id', exact: true }))
      await page.keyboard.press('Enter')
      const heading = details.getByRole('heading', { level: 2 })
      await expect(heading).toContainText('users')
      await expect(details).toBeFocused()
      await expect(heading).toBeInViewport()
      await page.keyboard.press('Tab')
      await expect(details.getByRole('button', { name: /字段结构/ })).toBeFocused()
      await tabTo(page, details.getByRole('button', { name: /orders\.user_id/ }))
      await page.keyboard.press('Enter')
      await expect(heading).toContainText('orders')
      await expect(details).toBeFocused()
      await expect(heading).toBeInViewport()
    })
  })
}
