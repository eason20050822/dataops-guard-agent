import { expect, test as base, type Page } from '@playwright/test'
import type { Demo, Report } from '../src/domain'

// Every replay must work without a local API. Observe real browser traffic and
// exceptions through the last navigation, including all lazy-loaded pages.
const test = base.extend<{ monitor: void }>({
  monitor: [
    async ({ page }, use) => {
      const issues: string[] = []
      page.on('pageerror', (error) => issues.push(error.message))
      page.on('console', (message) => {
        if (message.type() === 'error') issues.push(message.text())
      })
      page.on('request', (request) => {
        if (new URL(request.url()).pathname.startsWith('/api/')) issues.push(request.url())
      })
      await use()
      expect(issues, 'The public demo must not call FastAPI or produce browser errors').toEqual([])
    },
    { auto: true },
  ],
})

async function openReplay(page: Page, hash: string): Promise<Demo> {
  const response = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/data/demo.json'))
  await page.goto('./#/' + hash)
  return (await response).json()
}

async function checkWidth(page: Page) {
  await expect
    .poll(
      () =>
        page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        ),
      { message: 'Only inner tables may scroll horizontally' },
    )
    .toBeLessThanOrEqual(1)
}

test('security: inspect one privacy decision, then reconcile the entire replay batch', async ({
  page,
}) => {
  const demo = await openReplay(page, 'security')
  const total = demo.attacks.length
  expect(total).toBeGreaterThanOrEqual(10)
  const cases = page.getByRole('region', { name: '预设案例' })
  const status = page.getByRole('region', { name: '本轮演练进度' })
  const example = demo.attacks.find((item) => item.id === 'R04')!
  const audit = example.run.audit!
  await expect(status).toContainText('0/' + total)
  await cases.getByRole('button', { name: '隐私保护', exact: true }).click()
  await expect(cases.getByRole('button', { name: /^回放 R/ })).toHaveCount(
    demo.attacks.filter((item) => item.layer === 'pii').length,
  )
  await cases.getByRole('button', { name: /^回放 R04/ }).click()
  const inspected = page.getByRole('article', { name: '案例详情' })
  await expect(inspected.getByRole('status')).toContainText('按预期拦截 · 隐私保护')
  await expect(inspected.getByRole('status')).toContainText(audit.fingerprint)
  await expect(inspected.getByRole('status')).toContainText('private_column')
  await expect(status).toContainText('1/' + total)
  const log = page.getByRole('region', { name: '审计记录' })
  await log.getByRole('checkbox', { name: '只看拦截' }).check()
  await log.locator('summary').filter({ hasText: audit.code }).click()
  await expect(log.getByText(audit.run_id, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '回放全部 ' + total + ' 项' }).click()
  await expect(status.getByRole('status')).toHaveText(
    '本轮完成 ' + total + '/' + total + '已拦截 ' + total + '层级符合预期 ' + total,
    { timeout: 12000 },
  )
  await expect(cases.getByRole('button', { name: /按预期拦截$/ })).toHaveCount(total)
  await log.getByRole('button', { name: '查看更多记录' }).click()
  await expect(log.locator('summary')).toHaveCount(total)
  await checkWidth(page)
})

test('catalog: find an alias, follow the refund FK, check sample privacy and replay the metric', async ({
  page,
}) => {
  const demo = await openReplay(page, 'knowledge')
  const metric = demo.metrics.find((m) => m.id === 'valid_gmv')!
  await expect(page.getByRole('group', { name: '指标目录' }).getByRole('button')).toHaveCount(
    demo.metrics.length,
  )
  await page.getByRole('searchbox', { name: /搜索指标/ }).fill('有效流水')
  const detail = page.getByRole('article', { name: '口径详情' })
  await expect(detail.getByRole('heading', { level: 2 })).toContainText(metric.title)
  await expect(detail).toContainText(metric.formula)
  await expect(detail).toContainText(metric.pitfall)
  await detail.getByRole('button', { name: /refunds$/ }).click()
  await expect(page).toHaveURL(/#\/knowledge\?tab=schema$/)
  const graph = page.getByRole('group', { name: '实体关系图' })
  await expect(graph.getByRole('button')).toHaveCount(8)
  await expect(graph.getByRole('button', { name: /refunds/ })).toHaveAttribute('aria-pressed', 'true')
  const schema = page.getByRole('article', { name: '数据表详情' })
  await schema.getByRole('button', { name: 'orders.order_id', exact: true }).click()
  await expect(schema.getByRole('heading', { level: 2 })).toContainText('orders')
  await schema.getByRole('button', { name: 'users.user_id', exact: true }).click()
  await schema.getByRole('button', { name: /样本数据/ }).click()
  const samples = schema.getByRole('table')
  await expect(samples.locator('tbody tr')).toHaveCount(3)
  await expect(samples.getByRole('columnheader', { name: 'user_id' })).toBeVisible()
  await expect(samples).not.toContainText(/phone|email|@example\.invalid/i)
  await page.goBack()
  await expect(detail).toContainText(metric.title)
  await detail.getByRole('button', { name: /回放示例/ }).click()
  await expect(page).toHaveURL(/#\/ask$/)
  await expect(page.getByLabel('输入经营问题')).toHaveValue(
    demo.examples.find((item) => item.run.metric_id === metric.id)!.question,
  )
  await expect(page.getByRole('button', { name: '赞同并记住' })).toBeVisible()
})

test('memory: persist a correction across reload, cancel once, then remove and verify', async ({
  page,
}) => {
  const demo = await openReplay(page, 'ask')
  await page.getByRole('button', { name: '纠偏', exact: true }).click()
  const note = '复核订单日期归属与已结算退款。'
  await page.getByLabel('口径说明', { exact: true }).fill(note)
  await page.getByRole('button', { name: '保存纠偏' }).click()
  await expect(page.getByRole('button', { name: '已存入记忆' })).toBeDisabled()
  await page.getByRole('link', { name: '口径与记忆' }).click()
  await page.getByRole('tab', { name: /长期记忆/ }).click()
  await expect(page).toHaveURL(/#\/knowledge\?tab=memory$/)
  await page.reload()
  await page.getByLabel('筛选反馈类型').selectOption('correction')
  await page.getByRole('searchbox', { name: /搜索问题/ }).fill('归属')
  const card = page.getByRole('article').filter({ hasText: note })
  await expect(card).toContainText(demo.examples[0].question)
  await card.getByText('查看 SQL', { exact: true }).click()
  await expect(card.locator('pre')).toHaveText(demo.examples[0].run.sql)
  await card.getByRole('button', { name: '删除记忆' }).click()
  const modal = page.getByRole('dialog', { name: /删除这条记忆/ })
  await modal.getByRole('button', { name: '取消' }).click()
  await expect(modal).not.toBeVisible()
  await card.getByRole('button', { name: '删除记忆' }).click()
  await modal.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByRole('heading', { name: '还没有保存的记忆' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: '还没有保存的记忆' })).toBeVisible()
})

test('evaluation: verify reported denominators, switch cases and architectures, open the corresponding replay', async ({
  page,
}) => {
  const response = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/data/eval.json'))
  await openReplay(page, 'eval')
  const report: Report = await (await response).json()
  const questions = report.cases.filter((item) => item.category !== 'security')
  const complete = report.architectures.find((a) => a.id === 'full')!
  expect(questions.length).toBeGreaterThanOrEqual(30)
  expect(complete.ex.total).toBe(questions.length)
  expect(complete.ex.passed).toBe(questions.filter((item) => item.outcomes.full.passed).length)
  await page.getByRole('button', { name: '评分方法' }).click()
  await expect(page.getByRole('heading', { name: '如何计分' })).toBeVisible()
  await page.getByText('查看分子与分母').click()
  const ex = page.getByRole('row').filter({ hasText: '执行准确率' })
  await expect(ex.getByRole('cell').last()).toContainText(
    complete.ex.passed + ' / ' + complete.ex.total,
  )
  const details = page.getByRole('region', { name: '评测明细' })
  await details.getByRole('button', { name: /故障注入/ }).click()
  await expect(details.locator('tbody tr')).toHaveCount(report.repairs.length)
  await details.getByRole('button', { name: /逐题明细/ }).click()
  await details.getByRole('button', { name: '下一页' }).click()
  await expect(details.getByRole('button', { name: /^B11/ })).toBeVisible()
  await details.getByRole('textbox', { name: '搜索评测题' }).fill('M01')
  await details.getByRole('button', { name: /^M01/ }).click()
  const item = report.cases.find((x) => x.id === 'M01')!
  const selector = details.getByRole('group', { name: '选择架构查看结果' })
  await selector.getByRole('button', { name: '直接生成' }).click()
  await expect(details).toContainText(item.outcomes.direct.detail)
  await selector.getByRole('button', { name: '完整架构' }).click()
  await details.getByText('查看主查询 SQL').click()
  await expect(details.locator('pre')).toHaveText(item.outcomes.full.sql)
  await details.getByRole('button', { name: '在问数台打开' }).click()
  await expect(page.getByLabel('输入经营问题')).toHaveValue(item.question)
  await expect(page.getByRole('region', { name: '数据可视化' })).toBeVisible()
})

test('mobile: evaluation deep link, security handoff, compact ER layout and tab navigation', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await openReplay(page, 'eval?case=R06&arch=full')
  await expect(page.getByRole('textbox', { name: '搜索评测题' })).toHaveValue('R06')
  await expect(page.getByText('multiple_statements', { exact: true })).toBeVisible()
  await page.getByText('查看原始样本', { exact: true }).click()
  await checkWidth(page)
  await page.getByRole('button', { name: '打开安全演练' }).click()
  await page.getByRole('button', { name: /^回放 R06/ }).click()
  await expect(page.getByRole('article', { name: '案例详情' })).toContainText('multiple_statements')
  await checkWidth(page)
  await page.getByRole('button', { name: '打开导航' }).click()
  await page.getByRole('link', { name: '口径与记忆' }).click()
  await page.getByRole('tab', { name: /指标口径/ }).press('ArrowRight')
  await expect(page.getByRole('tab', { name: /表关系/ })).toHaveAttribute('aria-selected', 'true')
  const graph = page.getByRole('group', { name: '实体关系图' })
  await graph.getByRole('button', { name: /daily_traffic/ }).click()
  await page.getByRole('button', { name: /样本数据/ }).click()
  await expect(page.getByRole('columnheader', { name: 'conversions' })).toBeVisible()
  await checkWidth(page)
})

test('evaluation: export the exact published artifact and inspect available paired runs', async ({
  page,
}) => {
  const response = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/data/eval.json'))
  await openReplay(page, 'eval')
  const report: Report = await (await response).json()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出 JSON' }).click()
  const file = await download
  expect(file.suggestedFilename()).toBe('dataops-eval-' + report.version + '.json')
  const stream = await file.createReadStream()
  const chunks: Buffer[] = []
  for await (const chunk of stream) chunks.push(chunk)
  expect(JSON.parse(Buffer.concat(chunks).toString('utf8'))).toEqual(report)

  // V1 remains a runnable reference. Pair the same question set only when
  // multiple snapshots and measured memory results have been published.
  if (report.history && report.history.length > 1) {
    const comparison = page.getByRole('group', { name: '对比方式' })
    await comparison.getByRole('button', { name: /v1.*v2/i }).click()
    await expect(page.getByRole('heading', { name: '同题复测' })).toBeVisible()
    for (const snapshot of report.history) {
      await expect(
        page
          .getByRole('group', { name: '对比图例' })
          .getByText(snapshot.version + ' · ' + snapshot.total + ' 题', { exact: true }),
      ).toBeVisible()
    }
    await comparison.getByRole('button', { name: '三组架构' }).click()
    await expect(page.getByRole('heading', { name: '架构对比' })).toBeVisible()
  }
  if (report.memory) {
    const study = page.getByRole('group', { name: '实验类型' })
    await expect(page.getByRole('heading', { name: '记忆实验' })).toBeVisible()
    const { controls, cold, warm } = report.memory
    expect(cold.total).toBe(warm.total)
    await expect(page.getByText('防误用对照通过', { exact: false })).toContainText(
      controls.passed + ' / ' + controls.total,
    )
    await study.getByRole('button', { name: 'Token' }).click()
  }
  await expect(page.getByRole('heading', { name: '上下文开销' })).toBeVisible()
  await checkWidth(page)
})
