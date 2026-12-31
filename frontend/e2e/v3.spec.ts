import { expect, test, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import type { Arm, Split, Study } from '../src/contracts/types'

const names: Record<Arm, string> = { baseline: 'A', ast: 'B', full: 'C' }
const pictures: Record<Split, string> = { original: '原题 · 15', blind: '冻结后盲题 · 15' }

async function openStudy(page: Page) {
  const incoming = page.waitForResponse((r) => r.url().endsWith('/data/v3.json'))
  await page.goto('/#/eval?tab=v3')
  const report: Study = await (await incoming).json()
  await expect(page.getByRole('region', { name: '逐题执行准确率' })).toBeVisible()
  return report
}

test('paired v3 compares all recorded candidates in two distinct splits', async ({ page }) => {
  test.setTimeout(150000)
  const errors: string[] = []
  const posts: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('request', (r) => {
    if (r.method() === 'POST') posts.push(r.url())
  })
  const report = await openStudy(page)
  expect(report).toEqual(JSON.parse(await readFile('public/data/v3.json', 'utf8')))
  const detail = page.getByRole('region', { name: '单题实测记录' })
  let count = 0
  for (const split of ['original', 'blind'] as const) {
    await page.getByRole('button', { name: pictures[split], exact: true }).click()
    const scores = report.summary.splits[split]
    const rows = report.cases.filter((c) => c.split === split)
    expect(rows).toHaveLength(15)
    const totals = Object.values(scores.arms)
    const events = page.getByLabel('按事件定位模型回答')
    const counts = {
      改写救回: totals.map((s) => s.rescued),
      最终返回错答: totals.map((s) => s.wrong_returned),
      拦截可执行错答: totals.map((s) => s.silent_events),
      改写丢条件: totals.map((s) => s.lost_obligation_events),
      扇出告警: totals.map((s) => s.multiplied),
      误拦正确候选: totals.map((s) => s.blocked_correct),
      首答正确却丢分: totals.map((s) => s.lost_correct),
    }
    for (const [name, parts] of Object.entries(counts)) {
      const n = parts.reduce((a, b) => a + b, 0)
      await expect(events.locator(`option[value^="${name}/"]`)).toHaveCount(n)
      if (!n) await expect(events.locator(`option[value="${name}"]`)).toBeDisabled()
    }
    for (const a of ['baseline', 'ast', 'full'] as const) {
      const menu = page.getByRole('group', { name: names[a] + ' 组逐题结果' })
      await expect(menu.getByRole('button')).toHaveCount(15)
      await expect(menu.locator('..').locator('.v3-hit strong')).toHaveText(
        scores.arms[a].correct + '/15',
      )
      expect(rows.filter((q) => q.arms[a].correct)).toHaveLength(scores.arms[a].correct)
      expect(rows.filter((q) => q.arms[a].rescued)).toHaveLength(scores.arms[a].rescued)
    }
    await expect(page.locator('.v3-estimate')).toHaveCount(3)
    await page.getByText('展开三组自愈、误拦与成本明细').click()
    await expect(
      page.locator('.v3-breakdown tbody tr').filter({ hasText: '模型调用次数' }).locator('td'),
    ).toHaveText(['baseline', 'ast', 'full'].map((a) => String(scores.arms[a as Arm].calls)))
    await page.getByText('展开三组自愈、误拦与成本明细').click()
    const inspector = page.getByLabel('选取配对题目')
    await expect(inspector.locator('option')).toHaveCount(15)
    for (const row of rows) {
      await inspector.selectOption(row.id)
      await expect(detail.locator('h3')).toHaveText(row.question)
      if (row.context) {
        const resolved = detail.locator('.v3-resolved')
        await expect(resolved).toContainText(row.resolved)
        await expect(resolved).toContainText(row.context.resolved_question)
      }
      for (const a of ['baseline', 'ast', 'full'] as const) {
        const run = row.arms[a]
        const pane = detail.getByRole('group', { name: '同题切换实验组' })
        await pane.getByRole('button', { name: new RegExp('^' + names[a] + ' ·') }).click()
        await expect(detail.locator('.v3-tally')).toContainText(run.calls.length + ' 次调用')
        if (run.calls.length > 1)
          await expect(detail.locator('.ct-revisions button')).toHaveCount(run.calls.length)
        for (const [index, c] of run.calls.entries()) {
          if (index > 0) await detail.locator('.ct-revisions button').nth(index).click()
          await expect(detail.locator('.ct-call')).toContainText('#' + c.sequence + ' ·')
          const output = detail
            .locator('details')
            .filter({ has: page.locator('summary', { hasText: '模型原始输出' }) })
            .locator('pre')
          if (!c.withheld) await expect(output).toHaveText(c.raw || '空响应')
          const step = run.attempts.find((t) => t.index === index + 1)
          await expect(detail.locator('.ct-check')).toHaveCount(step?.checks.length ?? 0)
          await expect(detail.locator('.ct-counter')).toHaveCount(step?.probes.length ?? 0)
          if (c.silent_block)
            await expect(detail.locator('.ct-call')).toContainText('拦下了可执行的错答')
          if (c.correct_block)
            await expect(detail.locator('.ct-call')).toContainText('误拦了命中参考的候选')
          if (c.lost_obligation) await expect(detail.locator('.ct-bad')).toBeVisible()
          count += 1
        }
        await detail.locator('.v3-values summary').click()
        await expect(detail.locator('.v3-value-grid>div').last().locator('tr')).toHaveCount(
          row.expected.values.length,
        )
      }
    }
  }
  const all = Object.values(report.summary.splits).flatMap((s) => Object.values(s.arms))
  expect(count).toBe(all.reduce((n, r) => n + r.calls, 0))
  expect(posts).toEqual([])
  expect(errors).toEqual([])
})

test('paired v3 preserves links, provenance and all ten four-turn decisions', async ({ page }) => {
  await page.goto('/#/eval')
  await page.getByRole('button', { name: 'v3 语义契约对照' }).click()
  const response = await page.request.get('/data/v3.json')
  const report: Study = await response.json()
  await page.getByRole('button', { name: pictures.blind }).click()
  await page.getByRole('group', { name: 'B 组逐题结果' }).getByRole('button', { name: /H14/ }).click()
  await expect(page).toHaveURL(/tab=v3.*split=blind.*arm=ast.*case=H14/)
  await page.reload()
  await expect(page.getByLabel('选取配对题目')).toHaveValue('H14')
  await expect(page.locator('.v3-resolved .entity-reference')).toHaveText('上轮第 2 行 · 渠道 · 广告')
  await expect(page.locator('.v3-resolved .carry')).toHaveCount(2)
  await expect(page.locator('.v3-resolved .changed')).toHaveCount(2)
  await expect(page.locator('.v3-resolved')).toContainText('移除分组')
  await expect(page.locator('.v3-arms [aria-pressed=true]')).toContainText('B · AST')
  await page.getByRole('button', { name: '手写反例' }).click()
  await expect(page.getByRole('dialog')).toContainText('不计入 7B 成绩')
  await page.getByRole('button', { name: '返回本题' }).click()
  await expect(page).toHaveURL(/tab=v3.*split=blind.*arm=ast.*case=H14$/)
  await expect(page.locator('.v3-arms [aria-pressed=true]')).toContainText('B · AST')
  const controls = page.getByRole('region', { name: '多轮安全回归' })
  for (const row of report.red) {
    await controls.getByRole('button', { name: row.id }).click()
    await expect(controls.locator('li')).toHaveCount(4)
    await expect(controls.locator('li').nth(2)).toContainText(row.code)
    await expect(controls.locator('li').last()).toContainText(row.resumed)
    await expect(controls).toContainText('2 → 2 → 3')
  }
  await page.getByText('冻结策略、权重与计分约定').click()
  for (const sha of [
    report.model.sha256,
    report.source.freeze_commit,
    report.source.seal_commit,
    report.sha256,
  ])
    await expect(page.locator('.v3-method')).toContainText(sha)
  const ready = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出公开记录' }).click()
  const file = await ready
  expect(JSON.parse(await readFile(await file.path(), 'utf8'))).toEqual(report)
})

test('paired v3 links directly to a measured event and restores the exact response', async ({
  page,
}) => {
  const report = await openStudy(page)
  const locator = page.getByLabel('按事件定位模型回答')
  const chosen = locator.locator('option:not([disabled])').filter({ hasText: '改写' }).first()
  const value = await chosen.getAttribute('value')
  const sequence = Number((await chosen.innerText()).split('#').pop())
  const row = report.cases.find((r) =>
    r.order.some((a) => r.arms[a].calls.some((c) => c.sequence === sequence)),
  )!
  const arm = row.order.find((a) => row.arms[a].calls.some((c) => c.sequence === sequence))!
  const version = row.arms[arm].calls.findIndex((c) => c.sequence === sequence) + 1
  expect(version).toBeGreaterThan(1)
  await locator.selectOption(value!)
  await expect(page).toHaveURL(new RegExp('arm=' + arm + '&case=' + row.id + '&v=' + version + '$'))
  await page.reload()
  await expect(page.locator('.ct-call')).toContainText('#' + sequence + ' ·')
  await expect(page.locator('.ct-revisions [aria-pressed=true]')).toContainText(
    '改写 ' + (version - 1),
  )
  await page.locator('.ct-revisions button').first().click()
  await expect(page).not.toHaveURL(/&v=/)
  await expect(page.locator('.ct-call')).toContainText('#' + row.arms[arm].calls[0].sequence + ' ·')
  await page.goto('/#/eval?tab=v3&case=' + row.id + '&arm=' + arm + '&v=99999')
  await expect(page.locator('.ct-revisions [aria-pressed=true]')).toContainText('首答')
})

test('paired v3 recovers from a missing study file without simulated values', async ({ page }) => {
  await page.route(
    '**/data/v3.json',
    (route) => route.fulfill({ status: 503, body: 'unavailable' }),
    { times: 1 },
  )
  await page.goto('/#/eval?tab=v3')
  await expect(page.getByRole('alert')).toContainText('实测记录读取失败')
  await expect(page.locator('.v3-row')).toHaveCount(0)
  await page.getByRole('button', { name: '重试' }).click()
  await expect(page.locator('.v3-row')).toHaveCount(3)
})

test('paired v3 remains usable at narrow widths with open inspection details', async ({ page }) => {
  await openStudy(page)
  await page.getByRole('button', { name: pictures.blind }).click()
  await page.getByLabel('选取配对题目').selectOption('H15')
  await page.getByText('展开三组自愈、误拦与成本明细').click()
  await page.getByText('冻结策略、权重与计分约定').click()
  await page.locator('.ct-definition summary').click()
  await page.getByText('模型原始输出', { exact: true }).click()
  for (const width of [320, 360, 390, 550, 768, 1024, 1280, 1536]) {
    await page.setViewportSize({ width, height: 850 })
    await page.evaluate(() => document.fonts.ready)
    const overflow = await page.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll<HTMLElement>(
          '.v3-section,.v3-cells,.ct-body,.v3-plot,.ct-audit,.v3-method,.ct-code pre',
        ),
      ]
        .filter((e) => e.scrollWidth > e.clientWidth + 1)
        .map((e) => e.tagName + '.' + e.className),
    )
    expect(overflow, 'Horizontal overflow at width ' + width).toEqual([])
  }
})
