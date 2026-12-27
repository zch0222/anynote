/**
 * 模型供应商上下文上限端到端用例：默认值、越界提示、保存回显与修改后持久化。
 * 需真实 Docker 栈；账号由环境变量注入，用例只操作自己新建的供应商。
 *
 * @author 称霸幼儿园
 */
import { expect, test, type Page } from '@playwright/test'

const ADMIN_USER = process.env.MANAGE_E2E_ADMIN_USER ?? 'e2emadmin01'
const ADMIN_PASS = process.env.MANAGE_E2E_ADMIN_PASS ?? 'ManageTest123'
const PROVIDER_KEY = `e2e-context-${Date.now()}`

/** 以超管账号登录并进入模型配置页 */
async function openModelsPage(page: Page) {
  await page.goto('/login')
  await page.getByLabel('用户名').fill(ADMIN_USER)
  await page.getByLabel('密码').fill(ADMIN_PASS)
  await page.getByRole('button', { name: /登录/ }).click()
  await expect(page).toHaveURL(/\/ai\/overview/, { timeout: 15000 })
  await page.goto('/ai/models')
  await expect(page.getByRole('heading', { name: '模型供应商目录' })).toBeVisible({ timeout: 10000 })
}

/** 用例新建的供应商所在行 */
function providerRow(page: Page) {
  return page.getByRole('row').filter({ hasText: PROVIDER_KEY })
}

test.describe('供应商上下文上限', () => {
  test.afterEach(async ({ page, baseURL }) => {
    await page.request.delete(`/api/proxy/ai/v1/admin/model-providers/${PROVIDER_KEY}`, {
      headers: { origin: baseURL ?? '' },
    })
  })

  test('新增预填默认值，越界时提示，修改后刷新仍保留', async ({ page }) => {
    await openModelsPage(page)
    await expect(page.getByRole('columnheader', { name: '上下文上限' })).toBeVisible()

    await page.getByRole('button', { name: '新增供应商' }).click()
    const dialog = page.getByRole('dialog')
    const limit = dialog.getByLabel('上下文上限 token（32000–1000000）')
    await expect(limit).toHaveValue('500000')
    await expect(dialog.getByText('单次请求发给模型的最大 token 数，不能超过所选模型的真实上下文长度')).toBeVisible()
    await dialog.getByLabel('供应商标识').fill(PROVIDER_KEY)
    await dialog.getByLabel('展示名称').fill('上下文上限用例')
    await dialog.getByLabel('Base URL').fill('http://context-limit.invalid/v1')
    await dialog.getByLabel('API Key').fill('sk-e2e-only')
    await dialog.getByLabel('模型列表（逗号分隔，自动去重）').fill('m1')

    for (const invalid of ['31999', '1000001']) {
      await limit.fill(invalid)
      await dialog.getByRole('button', { name: '保存' }).click()
      await expect(dialog.getByText('上下文上限需在 32000 到 1000000 之间')).toBeVisible()
    }
    await limit.fill('500000')
    await dialog.getByRole('button', { name: '保存' }).click()
    await expect(providerRow(page).getByText('500000', { exact: true })).toBeVisible()

    await providerRow(page).getByRole('button').first().click()
    await expect(limit).toHaveValue('500000')
    await limit.fill('128000')
    await dialog.getByRole('button', { name: '保存' }).click()
    await expect(providerRow(page).getByText('128000', { exact: true })).toBeVisible()

    await page.reload()
    await expect(providerRow(page).getByText('128000', { exact: true })).toBeVisible()
  })
})
