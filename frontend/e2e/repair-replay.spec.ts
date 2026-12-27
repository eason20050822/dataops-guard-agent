import { expect, test } from '@playwright/test'
import type { Report } from '../src/domain'

test('five repair records expose the actual guarded candidate, separate reference and both snapshots', async ({
  page,
}) => {
  const issues: string[] = []
  page.on('pageerror', (e) => issues.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') issues.push(m.text())
  })
  await page.setViewportSize({ width: 320, height: 760 })
  const loaded = page.waitForResponse((r) => r.url().endsWith('/data/eval.json'))
  await page.goto('./#/eval')
  const report: Report = await (await loaded).json()
  const panel = page.getByRole('region', { name: '评测明细' })
  await panel.getByRole('button', { name: /故障注入/ }).click()
  const trigger = panel.getByRole('button', { name: /H03.*查看修复/ })
  await trigger.focus()
  await page.keyboard.press('Enter')
  const d = page.getByRole('dialog', { name: 'SQL 自愈实录' })
  await expect(d).toBeVisible()
  await expect(d.locator('.fix-compare code')).toHaveText(["'completed'", "'paid'"])
  await expect(d.locator('.fix-explanation')).toContainText('结果为空')
  await d.locator('summary').click()
  const raw = d.getByLabel('修复实验 SQL')
  for (const item of report.repairs) {
    const trace = item.trace!
    await d.getByRole('button', { name: item.id + ' ' + item.title, exact: true }).click()
    await expect(d.locator('.fix-compare code')).toHaveText([trace.before, trace.after])
    await expect(d.locator('.fix-meta')).toContainText('2/2 份快照通过')
    for (const sample of trace.samples) {
      await d.getByRole('button', { name: '种子 ' + sample.seed }).click()
      const table = d.getByRole('table', { name: '种子 ' + sample.seed + ' 逐月金额核对' })
      await expect(table.locator('tbody tr')).toHaveCount(3)
      await expect(table.locator('tbody td:last-child')).toHaveText(['0.00', '0.00', '0.00'])
      await expect(table.locator('tbody tr td:first-of-type')).toHaveText(
        sample.actual.map((r) =>
          r.有效GMV.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
        ),
      )
    }
    const sql = d.getByRole('group', { name: 'SQL 来源' })
    for (const [label, expected] of [
      ['故障 SQL', trace.fault_sql],
      ['改写候选', trace.generated_sql],
      ['实际执行', trace.approved_sql],
      ['独立参考', trace.reference_sql],
    ]) {
      await sql.getByRole('button', { name: label, exact: true }).click()
      expect(await raw.textContent()).toBe(expected)
      if (label === '故障 SQL') await expect(raw.locator('mark').first()).toHaveText(trace.before)
    }
    const overflow = await d.evaluate((dialog) => {
      return [dialog, ...dialog.querySelectorAll('.modal-body,.fix-replay,.fix-check,pre')].map(
        (e) => e.scrollWidth - e.clientWidth,
      )
    })
    expect(Math.max(...overflow)).toBeLessThanOrEqual(1)
  }
  await page.keyboard.press('Escape')
  await expect(d).toHaveCount(0)
  await expect(trigger).toBeFocused()
  expect(issues).toEqual([])
})

test('keyboard pagination puts focus on the first visible case on the new page', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 690 })
  await page.goto('./#/eval')
  const panel = page.getByRole('region', { name: '评测明细' })
  for (const [name, first] of [
    ['下一页', 'B11'],
    ['上一页', 'B01'],
  ]) {
    const next = panel.getByRole('button', { name, exact: true })
    await next.focus()
    await page.keyboard.press('Enter')
    const question = panel.locator('.ev-row > button').first()
    await expect(question).toBeFocused()
    await expect(question).toContainText(first)
    await expect(question).toBeInViewport({ ratio: 0.8 })
    await page.keyboard.press('Tab')
    await expect(panel.locator('.ev-row > button').nth(1)).toBeFocused()
  }
})
