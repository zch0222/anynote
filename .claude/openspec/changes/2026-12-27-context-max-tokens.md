# 提案：上下文只设一个总上限，由模型供应商配置

> 日期：2026-12-27；在当前 `dev` 分支实施，不新切分支。
> 状态：已由用户确认。

## 背景与范围

Harness 每轮调用模型前都把历史和工具结果裁到 24000 token 以内。分配逻辑多次出问题，还会改动已发送的前缀，破坏供应商的前缀缓存。本次改为只设一个总上限：没超过时完整携带历史和全部工具轮次；超过时停止本次运行并提示新建会话，不丢弃任何内容。

上限按供应商配置，每次新运行读取一次。不新增端点，不改变事件类型和错误类别。

## 变更端点

| 方法 | 路径 | 变更 | 类型 |
|---|---|---|---|
| POST | `/v1/admin/model-providers` | 请求体新增必填字段 `contextMaxTokens` | [Breaking Change] |
| PUT | `/v1/admin/model-providers/{providerKey}` | 请求体新增必填字段 `contextMaxTokens` | [Breaking Change] |
| GET | `/v1/admin/model-providers`、`/v1/admin/model-providers/{providerKey}` | 响应新增 `contextMaxTokens` | 新增字段 |
| GET | `/internal/v1/model-providers/snapshot` | `providers[]` 新增 `contextMaxTokens` | 新增字段，仅内部签名调用 |

`contextMaxTokens` 是整数，范围 32000 到 1000000，含义是单次模型请求的上下文上限（token）。

## 数据库

`a_model_provider` 新增 `context_max_tokens int NOT NULL DEFAULT 500000`，已有供应商直接取默认值。迁移文件为 `infra/sql/migrations/2026-12-27-model-provider-context-max-tokens.sql`。

## Harness 行为

- 用量包含系统提示、工具定义、全部历史、本轮问题、全部工具轮次、退回修改内容和图像估算，按实际发给模型的内容计量；不回传给模型的思考不携带、不计量。
- 用量超过上限时，以既有类别 `BUDGET_CONTEXT_TOKENS` 结束运行，不调用模型。会话不锁定：调高上限后，同一会话可以继续提问。
- 用户看到的错误文案由 Java 按类别映射，`apps/web` 只显示允许列表里的文案，两处都加入新文案。
- 单条工具结果的 10000 字符限制不变。
- 删除运行参数 `context-tokens`；Nacos 中残留的键会被忽略。

## 已确认文案

| 位置 | 文案 |
|---|---|
| 管理台表单字段名 | 上下文上限 token（32000–1000000） |
| 管理台表单说明 | 单次请求发给模型的最大 token 数，不能超过所选模型的真实上下文长度 |
| 管理台表格表头 | 上下文上限 |
| 管理台前端校验 | 上下文上限需在 32000 到 1000000 之间 |
| Java 参数校验 | 上下文上限必须为 32000 到 1000000 之间的整数 |
| 运行超过上限 | 当前会话内容过长，请新建会话后继续 |

## 部署顺序

执行 SQL → 部署 Java → 部署 Python、管理台与 `apps/web`。Python 要求快照带有 `contextMaxTokens`，先于 Java 部署时新运行会以 `MODEL_UNAVAILABLE` 失败；Java 先于管理台部署时，旧管理台保存供应商会被参数校验拒绝。

## 验证计划

- Java：默认值、边界校验、新增、更新、管理视图、内部快照和超限文案。
- Python：未超限时完整携带、恰好等于上限、超过上限不调用模型、思考不回传时不计量，以及旧裁剪缺陷的回归用例。
- 管理台：解析、校验、表单回填和提交体；`apps/web`：超限文案原样显示。
- 本机 Docker：在管理台修改上限后，下一次新运行按新值生效；脚本化模型的真实栈用例通过。
