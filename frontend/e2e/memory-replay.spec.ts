import { expect, test, type Page } from '@playwright/test'
import type { Report } from '../src/domain'

async function readTrial(page: Page) {
  const data = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/data/eval.json'))
  await page.goto('./#/eval')
  const report: Report = await (await data).json()
  const open = page.getByRole('button', { name: '回放纠偏实验' })
  await open.click()
  const dialog = page.getByRole('dialog', { name: '纠偏实验回放' })
  await expect(dialog).toBeVisible()
  return { open, dialog, report, trial: report.memory! }
}

test('memory replay follows recorded corrections, SQL and keyed results on two seeds', async ({
  page,
}) => {
  const issues: string[] = []
  page.on('pageerror', (e) => issues.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') issues.push(m.text())
  })
  page.on('request', (r) => {
    if (r.method() !== 'GET' || new URL(r.url()).pathname.startsWith('/api/')) issues.push(r.url())
  })
  const { open, dialog, report, trial } = await readTrial(page)
  const previous = await page.context().storageState()
  const { curve, all_cold, all_warm, controls, core_replay } = trial
  await expect(dialog.getByRole('radio')).toHaveCount(curve.length)
  await expect(dialog.getByRole('button', { name: '上一轮' })).toBeDisabled()
  for (const score of [all_cold, all_warm, controls, core_replay.unchanged]) {
    await expect(dialog).toContainText(score.passed + ' / ' + score.total)
  }
  for (const sample of trial.examples) await expect(dialog).toContainText(sample.question)
  for (const [index, point] of curve.entries()) {
    if (index) await dialog.getByRole('button', { name: '下一轮' }).click()
    await expect(dialog.getByRole('radio').nth(index)).toBeChecked()
    const state = dialog.getByRole('status')
    await expect(state).toContainText(point.both.passed + ' / ' + point.both.total)
    await expect(state).toContainText(point.correct.join('、') || '0 题')
    if (!index) continue
    const item = trial.examples.find((e) => e.term === point.term)!
    const detail = report.cases.find((c) => c.id === item.id)!.outcomes.full
    await expect(dialog).toContainText(item.training_question)
    await expect(dialog).toContainText(item.question)
    await expect(dialog.getByRole('heading', { name: new RegExp(item.term) })).toContainText(
      item.metric,
    )
    const [group, measure] = detail.actual_columns!
    const rows = await dialog
      .getByRole('table')
      .locator('tbody tr')
      .evaluateAll((rr) => rr.map((r) => [...r.children].map((cell) => cell.textContent ?? '')))
    const keys = new Set([...detail.preview!, ...detail.secondary_preview!].map((row) => row[group]))
    expect(new Set(rows.map((row) => row[0]))).toEqual(keys)
    // Compare by group even when the second seed places a different channel first.
    for (const [key, a, b] of rows) {
      for (const [source, cell] of [
        [detail.preview!, a],
        [detail.secondary_preview!, b],
      ] as const) {
        const expected = source.find((row) => row[group] === key)?.[measure]
        if (expected == null) expect(cell).toBe('—')
        else expect(Number(cell.replace(/[¥,%]/g, ''))).toBe(expected)
      }
    }
    await dialog.getByText('对照两次 SQL', { exact: false }).click()
    const statements = dialog.locator('pre')
    await expect(statements.first()).toBeVisible()
    expect(await statements.allTextContents()).toEqual([item.training_sql, detail.sql])
  }
  await dialog.getByRole('button', { name: '回到开头' }).click()
  await expect(dialog.getByRole('radio', { name: /冷启动/ })).toBeChecked()
  await dialog.locator('.mr-checks summary').click()
  const controlsList = dialog.getByRole('list', { name: '逐项防误用对照' }).getByRole('listitem')
  await expect(controlsList).toHaveCount(controls.total)
  await expect(controlsList.filter({ has: page.getByText('通过', { exact: true }) })).toHaveCount(
    controls.passed,
  )
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
  await expect(open).toBeFocused()
  expect(await page.context().storageState()).toEqual(previous)
  expect(issues).toEqual([])
})

test('memory replay is keyboard navigable and keeps the evidence within narrow screens', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 690 })
  const { dialog, trial } = await readTrial(page)
  const steps = dialog.getByRole('radio')
  await steps.first().focus()
  await page.keyboard.press('ArrowRight')
  await expect(steps.nth(1)).toBeChecked()
  await steps.last().click()
  await expect(steps.last()).toBeChecked()
  await dialog.getByRole('button', { name: '上一轮' }).click()
  await expect(steps.nth(trial.curve.length - 2)).toBeChecked()
  await dialog.getByText('对照两次 SQL', { exact: false }).click()
  for (const [width, height] of [
    [320, 690],
    [390, 844],
    [730, 375],
    [768, 1024],
  ]) {
    await page.setViewportSize({ width, height })
    await expect
      .poll(() =>
        dialog.evaluate((el) =>
          Math.max(
            ...[el, ...el.querySelectorAll('.modal-body,[role=region],pre')].map(
              (n) => n.scrollWidth - n.clientWidth,
            ),
          ),
        ),
      )
      .toBeLessThanOrEqual(1)
    if (height > width) await expect(dialog.getByRole('button', { name: '下一轮' })).toBeInViewport()
  }
  await dialog.getByRole('button', { name: '关闭' }).click()
  await expect(dialog).not.toBeVisible()
})
