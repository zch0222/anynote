/**
 * useSaveProvider 单测：新增与编辑都把上下文上限以整数提交。
 *
 * @author 称霸幼儿园
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useSaveProvider } from '~/composables/ai/useModelProviders'
import { aiClient } from '~/lib/api/client'
import { emptyProviderForm } from '~/lib/schemas/model-provider'
import { runWithQueryClient } from '../vue-query'

vi.mock('~/lib/api/client', () => ({ aiClient: { POST: vi.fn(), PUT: vi.fn() } }))

const mockedPost = vi.mocked(aiClient.POST)
const mockedPut = vi.mocked(aiClient.PUT)

/** 构造后端成功信封 */
function success() {
  return { response: Response.json({ code: '00000', msg: '操作成功', data: null }) }
}

const form = {
  ...emptyProviderForm(),
  providerKey: 'volc',
  displayName: '火山引擎',
  baseUrl: 'https://a.com/v1',
  models: 'm1',
}

describe('useSaveProvider', () => {
  beforeEach(() => {
    mockedPost.mockReset().mockResolvedValue(success() as never)
    mockedPut.mockReset().mockResolvedValue(success() as never)
  })

  it('新增时提交默认上下文上限', async () => {
    const { result, dispose } = runWithQueryClient(() => useSaveProvider())
    await result.mutateAsync({ value: { ...form, apiKey: 'sk-x' }, editing: null })
    dispose()

    expect(mockedPost).toHaveBeenCalledWith(
      '/v1/admin/model-providers',
      expect.objectContaining({ body: expect.objectContaining({ contextMaxTokens: 500000, apiKey: 'sk-x' }) }),
    )
  })

  it('编辑时提交修改后的上下文上限，留空的 API Key 不提交', async () => {
    const { result, dispose } = runWithQueryClient(() => useSaveProvider())
    await result.mutateAsync({ value: { ...form, contextMaxTokens: ' 128000 ' }, editing: 'volc' })
    dispose()

    const [path, options] = mockedPut.mock.calls[0] as unknown as [string, { body: Record<string, unknown> }]
    expect(path).toBe('/v1/admin/model-providers/{providerKey}')
    expect(options.body.contextMaxTokens).toBe(128000)
    expect(options.body).not.toHaveProperty('apiKey')
  })
})
