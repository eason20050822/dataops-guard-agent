import { expect, test } from '@playwright/test'
import type { Inspection } from '../src/contracts/types'

test('workbench replays real recorded contracts and isolated teaching cases', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST') requests.push(r.url())
  })
  await page.goto('/#/ask')
  const loaded = page.waitForResponse((r) => r.url().endsWith('/data/contracts.json'))
  const open = page.getByRole('button', { name: '契约审计实验室' })
  await open.click()
  const records: Inspection = await (await loaded).json()
  expect(Object.keys(records.byRun)).toHaveLength(53)
  const dialog = page.getByRole('dialog', { name: 'SQL 语义契约审计与自愈差分' })
  await expect(dialog).toContainText('手写反例')
  await expect(dialog.locator('.ct-multiplied')).toContainText('704 行 / 692 个唯一主键')
  await expect(dialog.locator('.ct-multiplied')).toContainText('1.0173×')
  await expect(dialog.locator('.ct-ledger b')).toHaveText(['406,127.78', '102,831.56', '392,081.88'])
  await dialog.locator('.ct-definition summary').click()
  const binding = dialog.locator('.ct-bound li code')
  const expected = records.lab[0].audit.contract.requirements.map((r) => r.alternatives[0])
  await expect(binding).toHaveText(expected)
  const versions = dialog.getByRole('group', { name: '选择 SQL 版本' })
  await versions.getByRole('button', { name: /改写 1/ }).click()
  await expect(dialog.locator('.ct-fail summary')).toContainText(['指标表达式'])
  await dialog.getByText('指标表达式', { exact: true }).click()
  await expect(dialog.locator('.ct-fail dd').last()).toContainText('SUM(DISTINCT')
  await versions.getByRole('button', { name: /改写 2/ }).click()
  await expect(binding).toHaveText(expected)
  await expect(dialog.locator('.ct-ok')).toContainText('1.0000×')
  await dialog.getByText('查看规范化 SQL').click()
  await expect(dialog.locator('pre:visible')).toContainText('EXISTS')
  await dialog.getByRole('button', { name: '改写丢了条件' }).click()
  const diff = dialog.getByRole('region', { name: '改写前后 AST 差分' })
  for (const text of ['users.is_test = 0', 'orders.order_date BETWEEN', 'users.channel', 'refunds']) {
    await expect(diff.locator('.ct-minus').filter({ hasText: text }).first()).toBeVisible()
  }
  await expect(diff.locator('.ct-plus').filter({ hasText: 'users.region' }).first()).toBeVisible()
  await expect(diff.locator('.ct-bad')).toContainText('分组粒度')
  await versions.getByRole('button', { name: /改写 2/ }).click()
  await expect(dialog.locator('.ct-bad')).toHaveCount(0)
  await expect(dialog.locator('.ct-fail')).toHaveCount(0)
  await dialog.getByRole('button', { name: '假空集' }).click()
  await expect(dialog.locator('.ct-invalid')).toHaveCount(2)
  await expect(dialog.locator('.ct-invalid').filter({ hasText: /可选.*推荐/ })).toBeVisible()
  await expect(dialog.locator('.ct-invalid').filter({ hasText: /日期格式异常/ })).toBeVisible()
  await dialog.getByRole('button', { name: '真实零值' }).click()
  await expect(versions).toHaveCount(0)
  await expect(dialog.locator('.ct-empty')).toContainText('0 行')
  await expect(dialog.locator('.ct-ok')).toContainText('时间')
  await page.keyboard.press('Escape')
  await expect(open).toBeFocused()
  await page.locator('.ask-prompts').getByRole('button', { name: '有效 GMV', exact: true }).click()
  await page.getByRole('tab', { name: '语义契约' }).click()
  await expect(page.locator('.ct-check')).toHaveCount(13)
  await expect(page.locator('.ct-ok')).toContainText('1.0000×')
  await expect(page.locator('.ct-stage')).not.toContainText('等待')
  await page.locator('.ct-definition summary').click()
  await expect(page.locator('.ct-definition')).toContainText('orders.order_date')
  expect(requests).toEqual([])
})

test('audit links survive a refresh, preserve the question and ignore unknown examples', async ({
  page,
}) => {
  await page.goto('/#/ask?case=A01&lab=drift')
  const dialog = page.getByRole('dialog', { name: 'SQL 语义契约审计与自愈差分' })
  await expect(dialog.locator('.ct-bad')).toContainText('分组粒度')
  await dialog.getByRole('button', { name: '假空集' }).click()
  await expect(page).toHaveURL(/#\/ask\?case=A01&lab=typo$/)
  await page.reload()
  await expect(dialog.locator('.ct-invalid')).toHaveCount(2)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(/#\/ask\?case=A01$/)
  await page.goto('/#/ask?lab=invalid')
  await expect(dialog).toHaveCount(0)
  await page.goto('/#/ask?lab=grain')
  await expect(dialog.locator('.ct-multiplied')).toContainText('704 行')
})

for (const width of [320, 390, 820]) {
  test('audit and clause diff fit ' + width + 'px', async ({ page }) => {
    await page.setViewportSize({ width, height: 780 })
    await page.goto('/#/ask')
    await page.getByRole('button', { name: '契约审计实验室' }).click()
    await page.getByRole('button', { name: '改写丢了条件' }).click()
    await page.getByText('本轮诊断与修复建议').click()
    await page.getByText('查看规范化 SQL').click()
    await expect(page.locator('dialog .ct-code pre:visible')).toHaveCount(2)
    expect(
      await page.evaluate(() =>
        [
          document.documentElement,
          ...document.querySelectorAll<HTMLElement>(
            'dialog,.ct-body,.ct-diff,.ct-check,.ct-code pre',
          ),
        ].every((e) => e.scrollWidth <= e.clientWidth + 1),
      ),
    ).toBe(true)
  })
}
