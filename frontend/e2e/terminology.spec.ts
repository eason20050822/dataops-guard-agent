import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { Experience } from '../src/domain'

const port = Number(process.env.DATAOPS_E2E_PORT || 8087)
const api = 'http://127.0.0.1:' + port + '/api'
const live = '/?live=1&port=' + port + '#/ask'
const training = '2025 Q2 华南严选流水是多少？'
const changed = '请分渠道看2025 Q4华东的严选流水'

async function ask(page: Page, question: string, heading: string) {
  const input = page.getByRole('textbox', { name: '输入经营问题' })
  await input.fill(question)
  const response = page.waitForResponse(
    (r) =>
      r.url() === api + '/ask/stream' &&
      r.request().method() === 'POST' &&
      r.request().postDataJSON().question === question,
  )
  await input.press('Enter')
  expect((await response).ok()).toBe(true)
  await expect(input).toBeEnabled()
  await expect(page.getByRole('heading', { name: heading, exact: true }).first()).toBeVisible()
}

async function toggleMemory(page: Page) {
  await page.getByRole('button', { name: '运行设置' }).click()
  await page.getByRole('switch', { name: '召回长期记忆' }).click()
  await page.getByRole('button', { name: '完成', exact: true }).click()
}

test('reviewed terms transfer only the metric to new scopes and support revocation', async ({
  page,
}) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await page.goto(live)
  await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
  const correct = page.getByRole('button', { name: '纠偏', exact: true })
  const dialog = page.getByRole('dialog', { name: '纠正口径与查询' })
  const bind = dialog.getByRole('button', { name: '绑定团队叫法' })
  await correct.click()
  await expect(bind).toHaveCount(0)
  await dialog.getByRole('button', { name: '取消' }).click()
  await ask(page, 'SELECT COUNT(*) AS n FROM orders', '查询结果')
  await correct.click()
  await expect(bind).toHaveCount(0)
  await dialog.getByRole('button', { name: '取消' }).click()

  await ask(page, changed, '需要补充口径')
  await ask(page, training, '需要补充口径')
  await correct.click()
  // A stale SQL draft must never travel with a glossary mapping.
  await dialog.getByLabel('修订只读 SQL').fill('SELECT 7 AS draft')
  await dialog.getByLabel('口径说明').fill('这条说明仅针对原 SQL')
  await bind.click()
  const term = dialog.getByRole('textbox', { name: '团队叫法' })
  const metric = dialog.getByRole('combobox', { name: '标准指标' })
  await metric.selectOption('valid_gmv')
  await expect(metric.locator('option[value="attribution"]')).toHaveCount(0)
  await expect(metric.locator('option[value="order_frequency"]')).toHaveCount(0)
  const save = dialog.getByRole('button', { name: '保存绑定' })
  await expect(save).toBeDisabled()
  await term.fill('严选')
  await expect(save).toBeDisabled()
  await term.fill('星标买家规模')
  await expect(save).toBeDisabled()
  await term.fill('严选流水')
  await expect(dialog).toContainText('「严选流水」将按「有效 GMV」统计')
  await expect(save).toBeEnabled()
  await page.setViewportSize({ width: 375, height: 812 })
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
  await expect(save).toBeInViewport()
  const saving = page.waitForResponse(
    (r) => r.url() === api + '/feedback' && r.request().method() === 'POST',
  )
  await save.click()
  const response = await saving
  expect(response.ok()).toBe(true)
  const body = response.request().postDataJSON()
  expect(body).toMatchObject({ kind: 'correction', term: '严选流水', metric_id: 'valid_gmv' })
  expect(body).not.toHaveProperty('sql')
  expect(body.note).toBe('')
  const entry: Experience = await response.json()
  expect(entry.sql).toContain('2025-04-01')
  expect(entry.sql).toContain('华南')
  await expect(dialog).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '团队叫法已绑定' })).toBeVisible()
  await expect(page.getByText('查看绑定前的执行轨迹')).toBeVisible()
  await page.getByRole('button', { name: '重新问数' }).click()
  await expect(page.getByRole('heading', { name: '查询结果' }).first()).toBeVisible()
  await expect(page.getByText(/按口径重编译/).first()).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
  await ask(page, changed, '查询结果')
  await page.getByRole('button', { name: '表格视图' }).click()
  const table = page.getByRole('table')
  for (const [channel, amount] of [
    ['自然', '136,235.43'],
    ['广告', '105,245.47'],
    ['社交', '87,084.15'],
    ['推荐', '64,210.52'],
  ]) {
    await expect(table.getByRole('row').filter({ hasText: channel })).toContainText(amount)
  }
  await page.getByRole('tab', { name: '召回记忆' }).click()
  const evidence = page.getByRole('tabpanel')
  await expect(evidence).toContainText('严选流水 → 有效 GMV')
  await expect(evidence).toContainText('按口径重编译')
  await expect(evidence).not.toContainText('已复用 SQL')
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true)
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  await page.getByRole('button', { name: '查看原文' }).click()
  const sql = page.getByLabel('SQL 代码')
  await expect(sql).toContainText('华东')
  await expect(sql).toContainText('2025-10-01')
  await expect(sql).not.toContainText('华南')
  await expect(sql).not.toContainText('2025-04-01')
  await toggleMemory(page)
  await ask(page, changed, '需要补充口径')
  await toggleMemory(page)
  await ask(page, changed, '查询结果')
  await page.getByRole('link', { name: '管理叫法' }).click()
  await page.getByLabel('筛选反馈类型').selectOption('term')
  await page.getByRole('searchbox', { name: '搜索问题、备注或 SQL' }).fill('严选流水')
  const article = page.getByRole('article').filter({ hasText: training })
  await expect(article).toContainText('严选流水 → 有效 GMV')
  await article.getByText('查看绑定时的示例 SQL').click()
  await expect(article.locator('code')).toContainText(entry.sql)
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true)
  await article.getByRole('button', { name: '删除记忆' }).click()
  const removal = page.getByRole('dialog', { name: '删除这条记忆？' })
  await expect(removal).toContainText('严选流水')
  await removal.getByRole('button', { name: '确认删除' }).click()
  await expect(article).toHaveCount(0)
  await page.goto(live)
  await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
  await ask(page, changed, '需要补充口径')
  expect(errors).toEqual([])
})

test('a governed term remains revocable after an attribution run and a late like', async ({
  page,
}) => {
  const question = '2025 Q2 华南云帆流水是多少？'
  const follow = '2025 Q4 华东云帆流水相比 Q2 增长了多少？'
  const initial = await page.request.post(api + '/ask', { data: { question } })
  const cold = await initial.json()
  expect(cold.status).toBe('clarify')
  const taught = await page.request.post(api + '/feedback', {
    data: {
      run_id: cold.id,
      kind: 'correction',
      term: '云帆流水',
      metric_id: 'net_gmv',
    },
  })
  expect(taught.ok()).toBe(true)
  const rule = await taught.json()
  try {
    await page.goto(live)
    await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
    await ask(page, follow, '归因分析')
    await expect(page.locator('.result-summary')).toContainText('按口径重编译')
    await expect(page.locator('.result-summary')).not.toContainText('已复用 SQL')
    await expect(page.getByRole('link', { name: '管理叫法' })).toBeVisible()
    await expect(page.getByRole('button', { name: '赞同并记住' })).toHaveCount(0)
    await expect(page.locator('.bi-insights')).toContainText('16.71%')
    const replay = await (
      await page.request.post(api + '/ask', { data: { question: follow } })
    ).json()
    expect(replay.drills).toHaveLength(4)
    const save = await page.request.post(api + '/feedback', {
      data: { run_id: replay.id, kind: 'like' },
    })
    expect((await save.json()).id).toBe(rule.id)
    const entries: Experience[] = await (await page.request.get(api + '/memories')).json()
    expect(entries.filter((m) => m.question.includes('云帆流水')).map((m) => m.id)).toEqual([rule.id])
  } finally {
    expect((await page.request.delete(api + '/memories/' + rule.id)).ok()).toBe(true)
  }
  await page.reload()
  await expect(page.getByRole('heading', { name: '归因分析' })).toBeVisible()
  await ask(page, follow, '需要补充口径')
})

test('static replay offers local notes without a binding editor', async ({ page }) => {
  await page.goto('/#/ask')
  await page.getByRole('button', { name: '有效 GMV', exact: true }).last().click()
  await expect(page.getByRole('heading', { name: '查询结果' }).first()).toBeVisible()
  await page.getByRole('button', { name: '纠偏', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '纠正口径与查询' })
  await expect(dialog).toContainText('仅在本浏览器存储说明')
  await expect(dialog.getByRole('button', { name: '绑定团队叫法' })).toHaveCount(0)
  await expect(dialog.getByLabel('修订只读 SQL')).toHaveCount(0)
})
