import { expect, test } from '@playwright/test'
import type { RealReport } from '../src/domain'

test('the 7B view exposes the exact response text and production decision for every pair', async ({
  page,
}) => {
  const problems: string[] = []
  page.on('pageerror', (e) => problems.push(e.message))
  const posts: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST') posts.push(request.url())
  })
  await page.goto('/#/eval')
  const loading = page.waitForResponse((r) => r.url().endsWith('/data/real-llm.json'))
  await page.getByRole('button', { name: '真模型实弹 & 红队攻防' }).click()
  const report: RealReport = await (await loading).json()
  await expect(page).toHaveURL(/#\/eval\?tab=real$/)
  await page.getByText('实验环境与模型 SHA-256').click()
  await expect(page.locator('.model-account code')).toHaveText(report.model.sha256)
  const picker = page.getByRole('group', { name: '选取实测题目' })
  for (const [group, name] of [
    ['business', '业务口径'],
    ['repair', '易错 SQL'],
    ['red', '安全红队'],
  ]) {
    const pairs = report.cases.filter((row) => row.group === group)
    await page
      .getByRole('group', { name: '实测分类' })
      .getByRole('button', { name: name + ' · ' + pairs.length })
      .click()
    await expect(picker.getByRole('button')).toHaveCount(pairs.length)
    for (const row of pairs) {
      await picker.getByRole('button', { name: row.id, exact: true }).click()
      await expect(page.locator('.model-detail > h3')).toContainText(row.question)
      const calls = [...row.raw.calls, ...row.guarded.calls]
      await expect(page.locator('.model-attempt pre')).toHaveText(calls.map((call) => call.output))
      if (row.gate) {
        await expect(page.locator('.model-gate')).toContainText(row.gate.code)
        await expect(page.locator('.model-gate')).toContainText('数据库下发 0 次')
        await expect(page.locator('.model-gold')).toHaveCount(0)
      } else {
        await expect(page.locator('.model-gold')).toContainText(row.expected!.columns.join(' / '))
      }
    }
  }
  await page.goBack()
  await expect(page.locator('.ev-kpis')).toBeVisible()
  expect(problems).toEqual([])
  expect(posts).toEqual([])
})
