import { expect, test, type Page } from '@playwright/test'

async function remember(page: Page, example?: string) {
  if (example) {
    const prompt = page.locator('.ask-prompts').getByRole('button', { name: example, exact: true })
    await prompt.press('Enter')
  }
  const edit = page.getByRole('button', { name: '纠偏', exact: true })
  if (example) {
    await page.getByRole('button', { name: '赞同并记住' }).press('Enter')
  } else {
    await edit.press('Enter')
    const dialog = page.getByRole('dialog', { name: '纠正口径与查询' })
    await dialog.getByLabel('口径说明').fill('按成交日核对华东净额')
    await dialog.getByRole('button', { name: '保存纠偏' }).press('Enter')
    await expect(dialog).toHaveCount(0)
  }
  await expect(page.getByRole('button', { name: '已存入记忆' })).toBeDisabled()
  await expect(edit).toBeFocused()
  await expect(edit).toBeInViewport()
}

async function confirmRemoval(page: Page) {
  const dialog = page.getByRole('dialog', { name: /删除这条记忆/ })
  await expect(dialog.getByRole('button', { name: '取消' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(dialog.getByRole('button', { name: '确认删除' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(dialog).toHaveCount(0)
}

for (const viewport of [
  { width: 320, height: 690 },
  { width: 1440, height: 900 },
]) {
  test.describe('Feedback and case links at ' + viewport.width + 'px', () => {
    test.use({ viewport })

    test('cancel targets the original button and delete targets a neighboring question or empty state', async ({
      page,
    }) => {
      await page.goto('./#/ask')
      await remember(page)
      await page.keyboard.press('Tab')
      await expect(page.getByLabel('切换分析维度')).toBeFocused()
      await remember(page, '有效 GMV')
      await remember(page, '渠道复购')
      await page.goto('./#/knowledge?tab=memory')
      const cards = page.getByRole('article')
      await expect(cards).toHaveCount(3)
      const titles = cards.getByRole('heading', { level: 3 })
      const original = await titles.allTextContents()
      const middle = cards.nth(1).getByRole('button', { name: '删除记忆' })
      await middle.press('Enter')
      await expect(page.getByRole('dialog')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(middle).toBeFocused()
      await expect(titles).toHaveText(original)
      await page.keyboard.press('Enter')
      await confirmRemoval(page)
      await expect(titles).toHaveText([original[0], original[2]])
      await expect(titles.last()).toBeFocused()
      await expect(titles.last()).toBeInViewport()
      await page.keyboard.press('Tab')
      await expect(cards.last().getByRole('button', { name: '回放问题' })).toBeFocused()
      await page.keyboard.press('Tab')
      await expect(cards.last().getByRole('button', { name: '删除记忆' })).toBeFocused()
      await page.keyboard.press('Enter')
      await confirmRemoval(page)
      await expect(titles).toHaveText([original[0]])
      await expect(titles.first()).toBeFocused()
      await cards.getByRole('button', { name: '删除记忆' }).press('Enter')
      await confirmRemoval(page)
      await expect(page.getByRole('heading', { name: '还没有保存的记忆' })).toBeFocused()
    })

    test('only a valid case link focuses its row and navigation never starts an exercise', async ({
      page,
    }) => {
      await page.goto('./#/security')
      const cases = page.getByRole('region', { name: '预设案例' })
      const status = page.getByRole('region', { name: '本轮演练进度' })
      await expect(cases).toBeVisible()
      await page.keyboard.press('Tab')
      const first =
        viewport.width < 1001
          ? page.getByRole('button', { name: '打开导航' })
          : page.getByRole('link', { name: 'DataOps 首页' })
      await expect(first).toBeFocused()
      await page.goto('./#/eval?case=R13&arch=full')
      await page.getByRole('button', { name: '打开安全演练' }).press('Enter')
      const linked = cases.getByRole('button', { name: /^回放 R13 / })
      await expect(linked).toBeFocused()
      await expect(linked).toBeInViewport({ ratio: 0.9 })
      await expect(linked).toHaveAttribute('aria-pressed', 'true')
      await expect(status).toContainText('0/15')
      await page.keyboard.press('Tab')
      await expect(cases.getByRole('button', { name: /^回放 R14 / })).toBeFocused()
      await cases.getByRole('button', { name: '隐私保护', exact: true }).press('Enter')
      const next = cases.getByRole('button', { name: /^回放 R06 / })
      await expect(next).toHaveCount(0)
      await page.goto('./#/security?case=R06')
      await expect(next).toBeFocused()
      await expect(next).toBeInViewport({ ratio: 0.9 })
      await expect(status).toContainText('0/15')
      await page.keyboard.press('Enter')
      await expect(status).toContainText('1/15')
    })
  })
}

test('removing the last filtered item offers a keyboard path back to the other records', async ({
  page,
}) => {
  await page.goto('./#/ask')
  await remember(page)
  await remember(page, '有效 GMV')
  await page.goto('./#/knowledge?tab=memory')
  await page.getByRole('searchbox', { name: /搜索问题/ }).fill('成交日核对')
  await expect(page.getByRole('article')).toHaveCount(1)
  await page.getByRole('button', { name: '删除记忆' }).press('Enter')
  await confirmRemoval(page)
  await expect(page.getByRole('heading', { name: '没有符合条件的记忆' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: '清除筛选' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByRole('article')).toContainText('有效')
})
