# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) and Codex (via AGENTS.md → CLAUDE.md) when working with code in this repository.

> 本仓库 **Claude Code 与 Codex 共用此文件**。`AGENTS.md` 仅是指向本文件的指针，避免双份维护。

## 仓库定位

Anynote 是 **polyglot monorepo**，三种语言栈通过 pnpm workspace + Turborepo + Maven multi-module 编排：

- `services/` — Java 21 · Spring Boot 3.3.4 · Spring Cloud 2023.0.3（9 个微服务 + Feign API 模块 + common 共享库 + BOM）
- `apps/web/` — Next.js 15 · React 19（**Phase 5 重写，M0-M8 已实现并验收；M8 于 2026-09-11 完成，发版待定**）。桌面版在 `app/(workspace)/**`，移动端在 `app/(mobile)/m/**`（M10.x，见 `docs/mobile/`）
- `apps/manage/` — Nuxt 4 · Vue 3.5 · Nuxt UI v4（**服务管理后台，M20 一期已实现**：`ssr: false` + Nitro 超管 BFF，仅 `ADMIN_X` 可登录；AI 运行概览、模型供应商与逻辑模型配置、24 项知识检索参数、Agent Trace 检查器）。容器 `anynote-manage-web` 回环 `:3080`，生产独立子域 `manage.YOUR_DOMAIN`，方案与里程碑见 `docs/manage/`
- `apps/web-legacy/` — Next.js 13.5（**旧前端，已完全下线**，线上只用 `apps/web`；目录暂留、不再修改，见下方「旧前端已下线」）
- `apps/collab/` — Node · yjs 13 · ws（协同编辑 WebSocket 服务，:1234；M8.1 自建，后端无此端点）。**房间契约 `note:<noteId>`**（M13.2 起）：令牌绑定房间与只读标志，`index` / `doc:<uuid>` 已退役。**笔记默认是非协同模式**（单人保存，`NEXT_PUBLIC_COLLAB_NOTES` 不设即关闭，2026-09-27 拍板），协同需以 `NEXT_PUBLIC_COLLAB_NOTES=1` 构建 web 显式开启。开启协同时 `note` 房间默认不落盘（客户端各自保存）；**打开 `COLLAB_SERVER_PERSIST` 后由协同服务经 note 内部端点写回 MySQL**（M14，见 `docs/collab-persistence/`）。产物由 tsup 打包（含 TS 源码包 `@anynote/editor-core`）
- `apps/desktop/` — Tauri 2 桌面壳（M8.2 骨架；构建需 Rust + MSVC 工具链，尚未编译验证）。**计划原地重做**为界面打包进安装包、直连网关的精简客户端，方案见 `docs/desktop/`（2026-10-01 草案，待拍板）
- `apps/cli/` — TypeScript CLI 前端 `@anynote/cli`（供人与 agent 操作知识库/笔记；直连 Gateway，配套 `.claude/skills/anynote-*`，方案见 `docs/cli/`）
- `ai-service/` — Python 3.12.14 · FastAPI · Pydantic v2；Harness 在线进程与独立可选 Whisper 进程，旧 LangChain 对话/PDF 实现已随 M16.2 删除
- `packages/api-client/` — `pnpm openapi:generate` 产出的 TS 客户端（**不要手改**，`src/` 已 gitignore）
- `packages/api-core/` — 前端与 CLI 共用的数据层（`ResData` 信封拆包、springdoc 包装对象 query 展平、笔记/知识库 zod schema）
- `packages/editor-core/` — 编辑器内核（TS 源码包）：TipTap 扩展的 schema 与 Markdown 规则、`coreExtensions()`、取标题规则、`EDITOR_SCHEMA_VERSION`。web 在其上叠加界面，协同服务用它做无界面转换；**改 schema 或 Markdown 规则必须递增 `EDITOR_SCHEMA_VERSION` 并登记 `schema-lock.json`**（测试卡死）
- `infra/` — docker-compose（中间件 + 全栈）+ SQL + nginx
- `openapi/` — spec 聚合与生成脚本

重构决策文档统一在 `docs/refactor/`：`REFACTOR_PLAN.md`（整体重构方案）、`FRONTEND_REFACTOR_PLAN.md`（前端 TipTap 方案）、`FRONTEND_MILESTONES.md`（Phase 5 可执行里程碑）、`TASKS.md`（Phase 进度跟踪）。**改动前先看相关文档，避免与重构方向冲突**。

## 当前重构进度

| Phase | 内容 | 状态 |
|-------|------|------|
| 0 | Monorepo 基础设施 | ✅ v0.1.0 |
| 1 | OpenAPI Contract First（Springdoc + 29 Controller 注解 + Gateway 聚合） | ✅ v0.2.0 — Phase 5 M0 已端到端验证通过，`openapi/specs/*.json` 6 份 baseline 入库；`packages/api-client/src/` 仍 gitignored，本地需跑一次 `pnpm openapi:generate` 派生 |
| 2 | Maven BOM（统一版本） | ✅ v0.3.0 |
| 3 | Spring Boot 3 + JDK 21 升级（javax→jakarta、Security 6、合并 ai+ai-nio） | ✅ v0.4.0 |
| 4 | 服务层重构（统一异常、REST 规范、HMAC 内部鉴权） | ✅ v0.5.0 — 收尾任务见 `docs/refactor/TASKS.md` L124-128 |
| 5 | 前端完全重写（TipTap + BFF + TanStack Query） | 🟡 **代码完成，发版待定** — M0-M7 已于 2026-09-11 全部 `--no-ff` 合并 `dev`。**M8（协同 + 桌面 + E2E/性能 + 收尾）同日完成**：`apps/collab` 自建协同服务 + `/docs` 协同文档库、`apps/desktop` Tauri 骨架与 `/api/auth/exchange` 令牌交换、Playwright 用例（2026-09-12 笔记模块重构后扩充，2026-09-16 UI 补稿后 **118** 条，2026-09-16 知识库概览还原后 **126** 条，2026-09-19 官网首页 D-19/M-14 落地后 **136** 条）、Lighthouse（性能 97-100 / 无障碍 100）、产物预算全绿；全仓前端单测 **1814**（2026-09-19 官网首页后，含落地页 26 条与中间件公开页分流 6 条）+ 协同服务 **75**。**未做**：桌面构建验证（本机无 Rust/MSVC 工具链）、删除 `apps/web-legacy/` 目录（旧前端已完全下线，2026-11-16 确认；目录删除时间另定）、合并 `main` 与打 tag `v0.6.0`。AI 流式与 PDF 上传仍受后端阻塞（见里程碑 M7.6）。详见 `docs/refactor/FRONTEND_MILESTONES.md` M7/M7.6/M8/M8.6/§5 与 `docs/refactor/TASKS.md` Phase 5；E2E 与性能门禁命令见 README「测试」 |
| 6 | Python AI 现代化（Pydantic v2） | ✅ v0.7.0 |
| 7 | OpenSpec 集成 | ✅ v1.0.0 |

**当前分支（2026-09-11 核对）**：`dev`。M2-M6 的 `phase/*` 分支已全部 `--no-ff` 合并进来，分支保留未删。`main` 是发布分支，日常合并目标是 `dev`。

**分支落点（2026-09-11 核对）**：M2.0 通过 `3865a2f` 合并 `dev`；M2 / M3 / M4 / M5 于 2026-09-11 按 `phase/5.2-auth-bff` → `phase/5.3-api-layer` → `phase/5.4-app-shell` → `phase/5.5-tiptap-core` 顺序逐个 `--no-ff` 合并 `dev`（`e6384e5` / `05c2598` / `c3c3597` / `7b96e67`），无冲突；合并后 `dev` 的 tree 与 `phase/5.5-tiptap-core` 为同一 OID。M6 自合并后的 `dev` 切出 `phase/5.6-notes`，同日 `--no-ff` 合并回 `dev`（`888c7da`）。详情见里程碑 M2-M6 / §5。

**认证契约（2026-09-08 用户确认并实现）**：Gateway 的外部私有请求仅接受 `Authorization: Bearer <token>`，取消旧 `accessToken` 请求头兼容；内部服务仍使用 Gateway 注入的已验证 `accessToken`。OpenAPI 已改为 HTTP Bearer/JWT，六份 baseline 已重生。旧前端尚未迁移，切换后的私有请求会失败。**刷新方案状态**：2026-09-08 的暂缓记录已由后续 M2 实现与验收更新；2026-09-10 自动刷新与并发刷新已通过真实栈测试。具体触发、重试和失败边界以里程碑 M2.1 为准，不将早期讨论建议当作现行方案。详见 `docs/refactor/FRONTEND_MILESTONES.md` M2.1 与 `.claude/openspec/changes/2026-09-08-gateway-bearer-only.md`。

**M2.1 登出契约补充（2026-09-08 用户确认）**：允许 `{ accessToken?, refreshToken? }`，至少一个非空白；仅 `rt` 时撤销该 refreshToken，不扩大到其他会话。已核对真实 Springdoc 契约并同步 OpenAPI 与 BFF；M2.3 页面与测试也已完成，M2 完整验收于 2026-09-10 通过。详见 `.claude/openspec/changes/2026-09-08-logout-refresh-token-only.md` 和 `docs/refactor/FRONTEND_MILESTONES.md` §5。

## 常用命令

### 开发环境启动（docker compose）

**Git 规约和本节启动步骤的单一来源都在 [`README.md`](./README.md)，本文件只列要点 + 引用**，避免双份维护。具体步骤详见：

- 三种启动场景（A=Dev Docker / B=IDEA 混合 / C=生产部署）→ [`README.md` 的「启动指南」节](./README.md#启动指南)
- 环境变量文件（`.env` / `.env.idea` / `.env.example` / `.env.idea.example`）的分工 → [「环境变量文件总览」](./README.md#环境变量文件总览必读)
- 生产部署密码必改清单 / Nginx 反代 / 备份建议 → [「场景 C：生产部署」](./README.md#场景-c生产部署)

要点速查（强制约束，**违反这些会踩坑**）：

- **dev 场景 `docker compose` 命令必须加 `--env-file infra/.env.dev.local`**（首次从 `infra/.env.dev.local.example` 拷贝并填写，不入库，只放开发用 AI 凭据主密钥 `ANYNOTE_AI_CREDENTIAL_KEY`）。原因：`infra/.env.idea`（IDEA 在宿主机跑 Java 时用）含 `127.0.0.1` 类 host 覆盖；若被 compose 自动加载，`ROCKETMQ_BROKER_ADVERTISE_IP=127.0.0.1` 会让 broker 广播错误地址，容器内 app 连不上 broker；主密钥缺失或更换会让已保存的模型供应商 Key 无法解密。
- **prod 必须显式 `--env-file infra/.env -f infra/docker-compose.yaml -f infra/docker-compose.prod.yaml`**，不带 dev override。生产关闭业务服务/中间件宿主机端口，使用 `restart: unless-stopped`，只给容器外 Nginx 发布**回环**入口 web:3000 / collab:1234 / gateway:8080（gateway 仅供 `api.YOUR_DOMAIN` 反代，见下方「CLI 直连 Gateway」）。
- **本地 Web 来源固定**：开发、浏览器验收与 E2E 一律使用 `http://localhost:3000`，协同地址使用 `ws://localhost:1234`。`docker-compose.dev.yaml` 已强制固定 Web 构建参数、运行时来源及 `COLLAB_ALLOWED_ORIGINS`，不得再通过 shell 或 `.env` 改成旧的内网 HTTPS 地址。BFF 会精确比对 Origin，来源不一致会让所有写请求在到达 Java 前返回 403，表现为 AI、登录、CLI 授权等不可用。
- **dev 全栈推荐命令**：

  ```bash
  docker compose --env-file infra/.env.dev.local \
    -f infra/docker-compose.yaml \
    -f infra/docker-compose.dev.yaml \
    up -d --build
  ```

  `docker-compose.dev.yaml`：app 容器 `restart: "no"`，启动失败立即 `Exited`，方便日志排查；中间件保留原 restart 策略。
- **前端容器化**：`infra/Dockerfile.web` 从入库 OpenAPI baseline 派生类型并构建 Next standalone；不挂载宿主机 `.next`，容器内不含 Nginx。`NEXT_PUBLIC_*` 是构建参数，域名变化要重建；运行时只注入服务端密钥。`docker-compose.web-dev.yaml` 提供前端 HMR；IDEA 中间件模式叠加 `docker-compose.middleware-idea.yaml`，宿主机前端读取 `apps/web/.env.local`。完整步骤仍以 README 为准。
- **新前端外部路由**：站点域（`YOUR_DOMAIN`）的 `/api/*` 和页面必须经 Next BFF，再由 Docker 内网调用 Gateway；外部 Nginx `/collab/*` 单独转协同容器，不能沿用旧模板把站点域的 `/api/` 直连 Gateway。**唯一例外**是给 CLI 用的独立子域 `api.YOUR_DOMAIN`（CLI 不经 BFF，见下条）。架构图见 [`docs/deployment-network.md`](docs/deployment-network.md)。
- **CLI 直连 Gateway**：`apps/cli` 不走 BFF，直接请求 `apiUrl + /api/<domain>/*`，因此生产需要一个 `api.YOUR_DOMAIN` 入口（模板 `infra/nginx/nginx.conf`），`anynote-gateway` 也是 prod 唯一保留回环端口的 Java 服务。**`api-url` 与 `web-url`（授权页所在站点）是两个独立配置**，`config set` 分别持久化；把站点域当 `api-url` 会让所有数据命令 404，`anynote doctor` 会报"被重定向，这个地址不是网关"。详见 [`apps/cli/README.md`](apps/cli/README.md)。
- **OpenAPI / TS 客户端**：后端 Controller 改完跑 `pnpm openapi:generate`，必须把 `openapi/specs/*.json` 一并提交（baseline 入库）；CI `openapi-check.yml` 会对 baseline diff 阻断漂移。`packages/api-client/src/` 仍 gitignored，从 specs 派生。

### 单服务 / 单模块

```bash
# Java 单服务（含依赖）
cd services && mvn clean install -pl note -am -DskipTests

# Java 单模块测试
cd services && mvn test -pl note
# Java 单测试类
cd services/note && mvn test -Dtest=NoteServiceTest

# 仓库根脚本
pnpm openapi:generate    # 从 Gateway 拉 spec → 生成 TS 客户端（需后端运行）
pnpm openapi:check       # 生成 + 与 baseline diff（与 CI 同行为）
pnpm typecheck           # turbo typecheck（含 @anynote/api-client）
pnpm services:build      # = cd services && mvn clean install -DskipTests
pnpm check               # Biome lint + format
pnpm format              # Biome format only
```

### 端到端与性能门禁（需生产构建 + 真实后端栈）

```bash
pnpm --filter web test:e2e          # Playwright 168 条用例：桌面 121（chromium）+ 移动端 47（mobile）；默认构建不开协同，协同相关用例自动跳过（跑它们需以 NEXT_PUBLIC_COLLAB_NOTES=1 构建 web，落库联调另需协同服务开 COLLAB_SERVER_PERSIST）
pnpm --filter web bundle:budget     # 首屏 JS ≤ 310KB、/m/* ≤ 250KB、编辑器 ≤ 250KB（gzip）
pnpm --filter web lighthouse:budget # 桌面 Performance ≥ 90、Accessibility ≥ 95
pnpm --filter web lighthouse:budget:mobile  # 移动口径 Performance ≥ 85、Accessibility ≥ 95
pnpm --filter @anynote/cli test:e2e # CLI 端到端：知识库/笔记增删改查闭环（需先 build CLI）
```

五者都**不进**默认 `pnpm test` 与 CI（与 `test:integration:auth` 同类）。前四者的注意事项、
门槛与踩坑见 [`README.md` 的「端到端与性能门禁」](./README.md#端到端与性能门禁m83)；
CLI 的见 [`apps/cli/README.md`](./apps/cli/README.md)。

> 两个 Playwright project 按文件名分工：`mobile-*.spec.ts` 只在 `--project=mobile`（Pixel 5）下跑，
> 其余只在 `chromium` 下跑。`workers: 1` 时这样避免全量时间翻倍。
> 移动端 Performance 门槛更低是**口径差异不是退化**（移动预设自带 4× CPU 降速 + 150ms RTT）。

## 后端服务一览

| 服务目录          | 端口   | 职责                                  |
|-------------------|--------|---------------------------------------|
| `services/gateway`  | 8080   | API 网关：路由、JWT 验证、CORS、XSS 过滤 |
| `services/auth`     | 8083   | 认证：登录、注册、Token 签发           |
| `services/system`   | 8091   | 用户、角色、权限、租户管理             |
| `services/note`     | 18091  | 笔记、知识库、文档、MOOC、视频         |
| `services/file`     | 8095   | 文件上传/下载（Huawei OBS / MinIO）   |
| `services/ai`       | 9065   | AI 对话（SSE）、RAG、Whisper、翻译     |
| `services/notify`   | 9066   | 消息通知、站内信                       |
| `services/job`      | 8093   | XXL-Job 任务执行                       |
| `services/manage`   | 18092  | 管理后台业务逻辑                       |
| `ai-service/`       | 8000   | Python FastAPI Harness（注册 `anynote-ai-harness`） |
| `ai-service/whisper_app.py` | 8001 | 可选 Whisper 独立进程（注册 `anynote-ai-whisper`） |
| `apps/collab/`      | 1234   | 协同编辑 WebSocket（Node，非 Spring；健康检查是 `/healthz` 不是 actuator） |

更详细的服务依赖、ResCode 表见 `.claude/context/backend.md`。

## 代码规范

### Java 后端

- **包结构**：`com.anynote.<module>.{controller, service, service/impl, mapper, model/{po, dto, vo}, config}`
- **响应**：统一 `ResData<T>` 包装，`code="00000"` 成功；业务错误抛 `BusinessException`，全局处理器统一转 `ResData`（**禁止 `return null` 未实现端点**，应 `throw new NotImplementedException(...)`）
- **Feign 接口**：定义在 `services/api/` 下，每个服务一个 artifact；`FallbackFactory` 一律 `return ResData.error(ResCode.INNER_*_SERVICE_ERROR)`，**不要抛异常**（会破坏熔断器）
- **内部鉴权**：内部端点必须加 `@InnerAuth`（servlet 用 `InnerAuthAspect`，Reactive 用 `InnerAuthWebfluxAspect` + `ContextWebFilter`）
- **OpenAPI 注解**：Controller 类 `@Tag(name="...")`；方法 `@Operation(summary="...", description="...")`；DTO 字段 `@Schema(description="...")`。**已全仓迁移 Springdoc，不要用旧的 `@Api` / `@ApiOperation` / `@ApiModelProperty`**
- **数据类型**：Java 原则上不允许用 `Map<String, Object>` 承载请求、响应、事件或落库数据，应定义具体的 BO / DTO / VO（字段裁剪也靠类完成）；确需使用必须事先与用户确认（2026-11-21 用户确认）。若依遗留的 PO 基类 `params` 不在此列

### 前端（apps/web，目标态）

- **数据获取**：TanStack Query，命名 `use<X>Query` / `use<X>Mutation` / `use<X>Infinite`
- **API 调用**：仅使用 `@anynote/api-client` 重导出的 typed client（基于 `openapi-fetch`），**禁止手写 fetch / axios 直调后端**
- **状态管理**：服务端状态走 TanStack Query；客户端 UI 状态走 Zustand（仅 sidebar、theme、commandPalette 等非敏感）
- **样式**：Tailwind CSS only，不写内联 style（动态值用 CSS 变量）
- **组件**：RSC 优先；需交互的组件才加 `'use client'`；shadcn/ui 原子组件不重复封装
- **认证**：token 仅存 httpOnly Cookie，通过 Next Route Handler（BFF）转发；前端 JS 永远拿不到 token
- **编辑器**：新前端**统一 TipTap**，废弃 Milkdown / Wangeditor / Vditor / Muya（详见 `docs/refactor/FRONTEND_REFACTOR_PLAN.md` 第六章）

#### 下拉框与弹层（防止深色主题回归）

- **禁止原生 `<select>` / `<option>`**：页面、设置表单和编辑器 NodeView 一律使用 `@/components/ui/select`（Base UI/shadcn）。原生弹层由浏览器与操作系统绘制，不能可靠消费项目的深浅色语义 Token；不得以“控件简单”或“减少 JS”为由绕开。
- **弹层必须整体上色**：背景与文字分别使用 `bg-popover` / `text-popover-foreground` 等语义 Token。禁止只给触发器上色、写死白底/黑字，或用 `dark:` 补丁掩盖原生弹层问题。
- **交互测试必须覆盖弹层**：新增或修改下拉框时，使用 `@/test/select` 的 `selectThemedOption` 走真实指针事件序列，断言选项位于带语义前景/背景色的组件弹层中，并覆盖本场景的值映射、占位与禁用行为。自定义 combobox 的 E2E 断言语义值或可见文本，不得沿用原生 `<select>` 的操作方式。
- **可见 UI 必须做浏览器验收**：至少检查深色主题，涉及主题或弹层时深浅两态都要展开核对；同时检查选中项和至少一个未选中项，不能只截图关闭状态的触发器。无法执行真实浏览器检查时，必须在交付说明中明确写“未验证”，不得以 jsdom 通过代替视觉验收。
- **共享弹层受体积门禁约束**：在首屏共享模块引入或调整 Select/Popover/Menu 运行时后，必须跑生产构建与 `pnpm --filter web bundle:budget`；已有懒加载不得为简化代码改回静态引入。

### Python AI 服务

- **配置**：`core/config.py` 的 `Settings(BaseSettings)` 读环境变量；通过 `get_settings()` 的 `@lru_cache` 单例注入
- **类型**：Pydantic v2，用 `X | None` 而非 `Optional[X]`；DTO `model_config = ConfigDict(...)`、`@field_validator`、`.model_dump()` / `.model_validate()`
- **路由注解**：每个端点写 `tags`、`summary`、`responses`，确保 `/v3/api-docs` 输出可被前端类型生成消费
- **依赖注入**：用 FastAPI `Depends(...)`，不要在模块顶层用全局单例
- **Harness 边界**：`harness/` 不引用 FastAPI；除组装入口 `runtime.py` 外不导入 `agents`、`tools`、`retrieval`、`clients`；预算、超时、功能开关经 Nacos 热更新，供应商 CRUD 由 Java 管理，Python 在每次新运行读取一次配置快照；上下文总上限只取供应商的 `context_max_tokens`，不在 Nacos 或代码里另设
- **改 Agent 循环、回答核对、上下文或指令之前，先读 [`docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md`](docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md)**：加规则的条件、红线与复杂度上限。评测或评审没过时，不要直接在循环里加判断

## 测试要求（强制）

**前后端任何代码改动完成后都必须附带单元测试，没有测试的改动不算完成，不允许提交。**

### 覆盖范围

| 必须写单测 | 可豁免 |
|---|---|
| Service / ServiceImpl 的业务逻辑（分支、边界、异常路径） | 纯 DTO / VO / PO（无逻辑的 getter/setter） |
| 工具类、校验器、序列化 / 反序列化 | MyBatis Mapper 接口（无自定义 SQL 逻辑时） |
| 前端 hooks（`use*Query` / `use*Mutation` / 自定义 hook） | 生成代码（`packages/api-client/src/`、`components/ui/` 的 shadcn 原件） |
| 前端纯函数（`lib/**`、序列化、格式化） | 纯展示型 RSC（无状态无分支） |
| BFF Route Handler（cookie 设置、鉴权转发、refresh 并发） | 配置文件、常量表 |
| Python service 层与 Pydantic 校验逻辑 | |
| 构建期脚本里的判定逻辑（`apps/web/scripts/lib/**` 的预算与门槛） | 脚本里读盘 / 起浏览器的 IO 外壳 |
| 协同服务的协议、握手准入、持久化与房间生命周期（`apps/collab/src/**`） | |
| 编辑器内核的扩展定义、Markdown 规则、取标题规则与 schema 版本锁（`packages/editor-core/src/**`） | `apps/collab/scripts/spike/**`（一次性技术验证脚本） |
| CLI 的参数解析、输出信封、退出码映射、凭据存储与跨进程刷新锁、各命令的成功/失败路径（`apps/cli/src/**`） | `apps/cli/e2e/**`（另有真实栈端到端用例） |

**Bug 修复必须先写复现该 bug 的失败用例，再改代码**——否则无法证明修好了。

### 各栈约定

**Java**：JUnit 5 + Mockito。放 `services/<svc>/src/test/java/com/anynote/<module>/`，命名 `<被测类>Test`。

- **默认写纯单测**：`@ExtendWith(MockitoExtension.class)` + `@Mock` 打桩依赖，不连数据库 / Nacos / Redis
- `@SpringBootTest` 只在确实要验证 Spring 装配时用。它需要完整中间件才能跑，**不能作为默认选择**（现存的 `PermissionServiceTest` / `FileServiceTest` 就是这种，本地起不了中间件时跑不动）
- Feign 调用一律 mock；不要在单测里打真实服务

**前端**：Vitest + Testing Library。测试与被测文件同目录放 `__tests__/`，或同名 `*.test.ts(x)`。

- hooks 用 `@testing-library/react` 的 `renderHook`，外面套 `QueryClientProvider`（每个用例新建 `QueryClient`，`retry: false`）
- 网络层打桩到 `openapi-fetch` 客户端，不要 mock 全局 `fetch`
- Route Handler 直接调用导出的 `POST` / `GET` 函数并断言 `Set-Cookie`，不起真实 server
- 组件交互用 `fireEvent`（仓库未引入 `@testing-library/user-event`）

**协同服务（`apps/collab`）**：Vitest（node 环境）。纯逻辑（协议、房间名、准入、持久化）
直接测函数；`server.test.ts` 用端口 0 起真实实例并用真实 `ws` 客户端连——
不外接任何中间件，因此可以留在默认单测流程里。

**Python**：pytest。放 `ai-service/tests/`，命名 `test_<模块>.py`；依赖用 FastAPI `dependency_overrides` 替换，不打真实 LLM。

### 单测 / 集成测试的划分（强制）

**新写 `@SpringBootTest` 必须同时加 `@Tag("integration")`**，否则会混进默认单测流程，在没有中间件的 CI 上必然失败。父 pom 的 surefire 默认排除该 tag。

> 该排除项走 `${test.excluded.groups}` 属性而非在 `<configuration>` 里写死：插件配置的字面值优先级高于 `-D` 用户属性，写死的话命令行永远放不开。

### 运行与 CI

**测试栈、目录约定、运行命令、CI 配置的单一来源是 [`README.md` 的「测试」节](./README.md#测试)**，本节只保留约束，不重复命令。

> 注意 `pnpm services:build` 仍是 `-DskipTests`（它只负责产物构建，测试由 `.github/workflows/test.yml` 单独把关）。

## REST API 命名规范

- 路径用名词，不用动词：`POST /user/{id}/ban` 而非 `POST /banUser`
- 列表用 `/list`，子资源动作用 `/{id}/<action>`
- 分页参数固定为 `pageNum`（从 1 起）+ `pageSize`
- 路径前缀正在统一为 `/api/v1/*`（Phase 4 已部分完成，新端点必须遵守）

## 关键架构约束

### OpenAPI Contract-First 是 API 变更唯一路径

后端 Controller 改动**必须**：
1. 写/更新 `@Tag` / `@Operation` / `@Schema` / `@Parameter` 注解
2. 改完跑 `pnpm openapi:generate` 验证 spec 输出干净
3. 前端类型仅从 `packages/api-client/src/` 引用，禁止手写 fetch / axios 直调

工作流：在 `.claude/openspec/changes/` 写 `YYYY-MM-DD-<描述>.md` 变更提案 → 后端实现 → 跑生成脚本 → 前端基于新类型实现。详见 `openapi/WORKFLOW.md` 与 `.claude/openspec/`。

### 服务间调用：HMAC 签名 + `@InnerAuth`（非显然）

内部 Feign 调用由 `FeignRequestInterceptor` 自动注入 `from-source: inner` + `X-Internal-Timestamp` + `X-Internal-Sign: HMAC-SHA256(secret, timestamp)`。被调端用 `@InnerAuth` 注解（AOP）校验。密钥是配置项 `anynote.internal.secret`（环境变量 `ANYNOTE_INTERNAL_SECRET`，`InternalSecretProperties` 统一读取），未配置时回落到随仓库公开的默认值并在非 dev profile 打 WARN；协同服务（Node）按同一规则签名调用 note 内部端点，两边必须一致。**新增内部端点必须加 `@InnerAuth`**，否则可被外部直接访问。Reactive 服务用 `InnerAuthWebfluxAspect` + `ContextWebFilter`（Reactor 上下文桥接）。

### 配置中心是 Nacos，不是 application.yml

`services/*/src/main/resources/bootstrap.yml` 只含 Nacos 连接信息；运行时配置（数据库连接、Redis、第三方密钥、JWT secret 等）全在 Nacos。**改 application.yml 通常没用**，要去 Nacos UI（`http://localhost:8848/nacos`）改对应 Data ID。常用 Data ID 在 `infra/docker/nacos/configs/`。

### Gateway 数据源传递依赖陷阱（已知坑）

`anynote-common-redis` 经 `anynote-api-system` 间接引入 MyBatis Plus / JDBC，导致 Gateway 启动时尝试创建 DataSource。当前 workaround 是 Gateway 显式 `@SpringBootApplication(exclude = {DataSourceAutoConfiguration.class, ...})`。**改动 common-redis 或 api-system 依赖前看 `docs/refactor/TASKS.md` L124-128 三条收尾任务**。

### 响应格式统一为 `ResData<T>`

```json
{ "code": "00000", "msg": "操作成功", "data": { ... } }
```

业务错误也是 HTTP 200，靠 `code` 区分。常用：`A0160` 参数错误 / `A0301` 未授权 / `A0350` 缺少 accessToken / `B0001` 业务 / `B0400` 内部服务错误。完整 ResCode 见 `.claude/context/backend.md`。

### 数据库迁移

SQL 文件在 `infra/sql/`，**手动执行**（无 Flyway / Liquibase 自动化）。MyBatis Plus 自动填充 `createTime` / `updateTime`，业务代码不要手动赋值这两个字段。

### 旧前端已下线（2026-11-16 用户确认）

- `apps/web-legacy/` **已完全下线**，线上只使用 `apps/web`。**新功能与缺陷修复都只在 `apps/web` 做**，不再修改 legacy
- 目录暂留在仓库里，不在 workspace 内（`pnpm-workspace.yaml` 显式排除）；删除时间另定
- 后端改契约时不需要兼顾 legacy 的调用方式。它的私有请求（仍用旧 `accessToken` 头）和 AI 功能（调已删除的 `/api/aiNio/**`）早已失效

M8.4 当时为删除 legacy 定的三条前置条件（M7.6 后端缺口关闭、新前端接管线上流量稳定 1 周、
生产环境 E2E 全绿）是为保护线上流量设的，随旧前端下线不再适用；原记录见
`docs/refactor/FRONTEND_MILESTONES.md` M8.4。

## 上下文文档导航

需要更细节时按主题查：

- `.claude/context/backend.md` — 服务端口表、模块依赖、包结构、ResCode 速查
- `.claude/context/frontend.md` — 前端目录、Query Key 工厂、BFF 认证流程、协同编辑与两条派生凭据
- `docs/deployment-network.md` — 前端 Compose、外部 Nginx、生产与本地网络架构（启动步骤见 README）
- `.claude/context/api-contracts.md` — API 契约详细规范，含 Gateway 外部仅 Bearer 与内部身份头边界
- `openapi/WORKFLOW.md` — API-First 开发步骤
- `.claude/openspec/README.md` — OpenSpec 使用说明
- `.claude/openspec/changes/` — API 变更提案归档
- `CONTRIBUTING.md` — 代码规范要点
- `apps/desktop/README.md` — 桌面壳的令牌交换流程、构建前置条件与未验证项
- `docs/cli/` — CLI 前端：`CLI_PLAN.md`（技术方案）、`CLI_MILESTONES.md`（M9.x 进度，**M9.7 地址配置与网关自检修复已完成**——`api-url`/`web-url` 两项独立持久化、`doctor` 探针不再假阳性、生产新增 `api.YOUR_DOMAIN` 网关入口）、`COMMANDS.md`（**生成物**）
- `docs/desktop/` — 精简桌面客户端 + 知识库「Git 仓库」模块（**v0.1 草案，2026-10-01，D1–D11 待拍板，未开工**）：`README.md`（摘要与待拍板决策）、`DESKTOP_PLAN.md`（推荐 Electron；主进程持有 Token、渲染进程 CSP `connect-src 'none'`；复用 CLI 的 `/cli/authorize` 浏览器授权；云端知识库 + 本地仓库 Typora 式编辑 + 调系统 git；编辑器保真三层方案 L1 原文兜底 / L2 记住写法 / L3 原样块；旧「令牌交换」链路退役清单）、`GIT_MODULE_PLAN.md`（git 只在桌面端执行，服务端只存绑定 / 游标 / 映射、不连仓库不存凭据；判定表、`git merge-file` 三方合并、崩溃恢复不变式；受笔记权限 `70000` 缺口限制先按个人知识库定位）、`DESKTOP_MILESTONES.md`（M15.0–M15.8）。取代 M8.2 的 Tauri 骨架方向
- `docs/manage/` — 服务管理后台前端（**v1.0 已拍板，2026-11-27，M20.0–M20.7 代码完成、验收收尾中**）：`README.md`（总览、范围与拍板结论）、`MANAGE_PLAN.md`（`apps/manage`：Vue 3.5 + Nuxt 4 `ssr: false` + Nuxt UI v4 + Nitro BFF；仅 `ADMIN_X` 超管可登录且非超管登录当场服务端销票；独立子域 `manage.YOUR_DOMAIN` / 本地容器 `:3080` 部署；一期实现 AI 运行概览看板、模型供应商与逻辑模型配置、24 项知识检索参数配置、完整 Agent Trace 检查器，`apps/web` 的 `/settings/providers` 已随 M20.7 退役；二期预留 `services/manage` 系统管理接入）、`MANAGE_MILESTONES.md`（M20.0–M20.7 执行计划，吸收原 M16.5 检索参数页与 M17.5 Trace 控制台；文末为 2026-11-28 的 M20 评审修复记录与验证结果，逐文件清单见 `docs/changelist/2026-11-28-manage-console-review-fixes.md`）
- `docs/ai-refactor/` — AI 模块重构（**v0.2 破坏性升级实施稿，2026-11-15；D1–D17、P1/P2 均已拍板；无正式生产环境（`app-01` 为在线测试环境），不保留旧 AI 路由别名或旧聊天端点兼容映射；M16.0–M16.6 已完成；M16.7 前端接入功能与真实栈验收完成，41 个既有历史格式文件暂不扩大清理；M16.4 按调整后的验收范围关闭；原 M16.5 检索参数管理页面与 M17.5 Trace 控制台已由 M20 `apps/manage` 吸收替代；2026-11-29 已更新 M16.8 目标：统一收编 11-18/11-28 遗留真模型验证、M17.6 与 M18 P4，移出重排与分词器消融，暂跳过真实 Embedding 语义评测；同日 M16.8 B 已执行（真实模型评测、M17.6 接口级核对、真实栈 E2E、消融；七项默认值保持不变，未达线项与顺带发现见里程碑「B 验收记录」；同日完成 17 条评审修复、B 测试暴露问题修复及后续 12 项复核修复，见里程碑「B 评审修复记录」与「B 测试暴露问题修复记录」）；视频总结与任务提交分析两个旧端点仍调用已删除的 Python 接口、当前不可用，已登记暂不处理（见 `AI_MILESTONES.md` M16.9「已知问题」）**；非本次引入的问题不纳入本次重构，验证数据见 `AI_MILESTONES.md`）：`README.md`（摘要、五项要求的对应与决策表）、`AI_RESEARCH.md`（调研报告：AI 链路 15 条缺陷——`services/ai` 按 Reactor 写却跑在 Servlet 栈导致取不到登录用户、三个 Feign 客户端指向不存在的 `anynote-ai`、非请求线程的 Feign 调用不带内部签名等；WebFlux 依赖面；知识库 8 类实体与三套权限口径；AI Agent Handbook 白皮书要点对应）、`AI_REFACTOR_PLAN.md`（三段分工：`services/ai` 业务接入 / `ai-service` Harness / `services/note` 内容与权限权威；按白皮书八类构建对象设计 Harness；Java 去 WebFlux 改 Spring MVC + 虚拟线程，网关与 notify 不在范围；Python 仍是 FastAPI + Nacos 注册，补内部签名、测试、容器化）、`KNOWLEDGE_RETRIEVAL_PLAN.md`（一期只读的知识检索 Agent：统一语料模型、两段式权限、索引完整性与规则版本、向量开关、水位、八个 `kb_*` 工具、证据与评测）、`indexer-stateless/INDEXER_STATELESS_REFACTOR_PLAN.md`（2026-11-30 已拍板并实施：ES 纯水位与 MySQL 文档状态分责，Pipeline 零跨轮可变业务状态、对账不读写水位、`/healthz` 仅返回 8 个白名单字段）、`resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md`（2026-12-01 已实施：续读评分器严格校验期望行号、标题跨度与推进偏移；仅离线评测，真实模型未重跑）、`harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md`（2026-12-26 已按推荐项实施：最后一轮、无参数 `report_not_found`、Agent `check`、9 个挂载点；结构门禁已接入，真实模型验收受本机环境阻塞；2026-12-27 历史限额与每轮裁剪改为供应商配置的上下文总上限，超过即停止并提示新建会话，契约见 `.claude/openspec/changes/2026-12-27-context-max-tokens.md`；同日删除模型轮数和工具次数上限，2026-12-28 再删除「连续 3 轮无新证据」，只由 90 秒时长和上下文总上限收束）、`harness-dev-guide/HARNESS_DEV_GUIDE.md`（2026-12-26：Harness 开发规范，含加规则的条件、红线、复杂度上限与规则登记表）、`PDF_OCR_VISION_PLAN.md`（OCR 建索引、原页图像精读；schema 4、RapidOCR、受限按页渲染、临时多模态图片通道与视觉发送审计）、`AI_MILESTONES.md`（M16.0–M19 及 Harness 循环简化实施记录，原 M16.4 历史记录与重开状态分开保留；2026-11-29 已按最新架构更新 M16.8 目标与收尾口径，并写入 M16.8 B 验收记录；M18 记录 OCR/视觉验收及未关闭项；M19 记录对话右侧栏）、`M16_4_ACCEPTANCE_AUDIT.md`（独立失败报告，不覆盖历史）、`M16_4_REPAIR_ACCEPTANCE.md`（固定九类、时延与清理的可重跑验收及原始证据；真实语义评测原移至 M16.8，2026-11-29 拍板暂跳过延后）、`KNOWLEDGE_AGENT_V3_PLAN.md`（知识库 Agent 版本 3：纯文本回复即申请完成、校验分级与回答标注、失败按类别给文案，附顺带发现的问题；2026-11-28 起首轮预取已彻底删除；**2026-11-17 已实施并完成 57 次真实模型重放**）、`KNOWLEDGE_AGENT_V3_CODE_REVIEW.md`（版本 3 代码实现评估，2026-11-17：结论良好，问题清单 1 高 3 中 8 低；代码下标问题已于 2026-11-18 修复，其余问题不在本批范围）、`AGENT_TRACE_VIEW_PLAN.md`（Agent 运行过程展示方案，**T1–T8 已于 2026-11-18 拍板，M17.0–M17.4 已实现并于 2026-11-21 完成评估修复与 Playwright E2E，M17.5 已由 M20 `apps/manage` 替代，M17.6 于 2026-11-29 并入 M16.8 统一收尾**：对话界面流式展示思考与工具调用，按读者在服务端投影脱敏，思考过程不出现用户无权访问的文档；管理控制台看完整 Trace；用户页面暂不展示轨迹）、`AGENT_TRACE_VIEW_CODE_REVIEW.md`（M17 实现评估与修复方案，2026-11-21：结构符合方案，但有 8 处阻断级缺陷，包括跨用户思考串流、Trace 全文开关失效、刷新回放不可用；含逐项修复方案、验收标准与修复批次；**2026-11-21 已按破坏性升级实施修复**：Nacos 过程展示开关全部去掉、事件与过程视图行统一 `id`、Java 去掉白名单改强类型、思考截断字数移到供应商表，门禁、8.3 真实栈核对与 Playwright E2E 已通过，8.4 并入 M16.8，第 0 节是修复记录；契约见 `.claude/openspec/changes/2026-11-21-agent-trace-view-repair.md`）、`AGENT_TRACE_VIEW_E2E.md`（M17 Playwright 端到端验收说明，2026-11-21：脚本化模型三轮输出思考与工具调用，编排脚本临时配置供应商与 `agent_main`、结束后原样恢复，桌面与移动端各一条用例的逐步断言、事后核对与通过标准；**2026-11-21 已通过**）、`AGENT_OUTPUT_TEXT_PLAN.md`（Agent 回答文本处理优化方案，**2026-11-18 已拍板并实现；离线、单测与真实栈验证完成，36 次真实模型重放已于 2026-11-29 执行，原三类未达线已于同日修复，结果见里程碑 M16.8「B 测试暴露问题修复记录」**：后端保留普通回答原文，引用编号两端在解析阶段按同一规则识别并共享用例；外链新标签打开，图片仅放行同源文件对象重定向；删除专用澄清终态并补历史引用说明；2026-11-28 定界符伪造问题随知识工具正文内联修复完成，方案见 `docs/ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md`；只涉及 AI Agent 模块，不动笔记模块）。修复契约见 `.claude/openspec/changes/2026-11-15-indexing-integrity-repair.md`（schema 3、规则版本、标题重嵌、完整性核验与可读过渡状态）。解除 M7.6 第 1 条的后端阻塞
- `docs/mobile/` — 移动端适配：`MOBILE_PLAN.md`（技术方案）、`MOBILE_MILESTONES.md`（M10.0–M10.5 进度 + 验收记录 + 与方案的偏差）、`UI_INVENTORY.md`（开工前逐页核对证据）。**M10.0–M10.4 已实现**（2026-09-12，分支 `feat/mobile-foundation`，未并 `dev`）：21 条 `/m/*` 路由落在 `apps/web` 的 `app/(mobile)/m/**` 路由段、不新开应用（认证 Cookie 是 host-only + `sameSite=strict`，刷新锁是进程级）；入口做 UA 分流（`?desktop=1` 逃生口 + 非身份的 `anynote_view` 偏好 Cookie），登录后落 `/m/dashboard`。**2026-09-16（M12 UI 补稿）补跑了移动端 E2E 与 Lighthouse**：`mobile-*.spec.ts` 41 条用例全绿、`lighthouse:budget:mobile` 5 条路由全达标（login 93 / m-dashboard 89 / m-notes 87 / m-docs 85 / m-ai-chat 89，门槛 85）——其中 `/m/dashboard` 修前 74 未达标，根因是 CLS 0.286，修后 0.024。**仍未做**：真机验收（见里程碑「验收记录」）。契约登记见 `.claude/openspec/changes/2026-09-12-mobile-route-segment.md`，逐文件清单见 `docs/changelist/2026-09-12-mobile-adaptation.md`
- `docs/minio/` — 对象存储链路：`MINIO_PLAN.md`（MinIO 修复方案 v1.0，2026-09-12）+ `MINIO_MILESTONES.md`（**M11.0–M11.5 已实施**，含逐项验收记录）。覆盖 note 侧上传任务端点补齐、MinIO 双 endpoint（内网 `endPoint` + 浏览器 `publicEndPoint`）、compose 建桶初始化、独立子域的 Nginx 反代与 CORS；§2 记录 9 条已核对的现状事实（含 `fileSize` 单位 bug 与 7 天预签名 URL 问题），§11 的 4 项待拍板已按建议落地（D3 仍为「本期不接」，协同文档图片另开工单）；逐文件清单见 `docs/changelist/2026-09-12-minio-note-image-upload.md`
- `docs/ui/` — UI 补稿（里程碑 M12）：`UI补稿设计图.md`（**设计依据**，2026-09-16 定稿：10 个页面 / 40 块画板 / 662 条图例，D-xx 桌面、M-xx 移动、F-xx 跳转流程、Q-xx 规范核对；**2026-09-19 并入官网首页 D-19 / M-14**，来自独立画布「Anynote 官网首页设计」，浅深各一版，编号表相应变为 D 19 / M 14）+ `ui-supplement/`（2 倍分辨率 PNG，屏幕类画板另附深色版）+ `UI补稿落地改造方案.md`（**落地依据**：逐任务写画板 / 文件 / 要点 / 测试 / 验收，附录 A 是 162 条改动的逐条落点、附录 B 是第 4 轮 5 块新画板的完整图例）。**视觉数值以画板图例为准**，方案只写代码怎么落。范围决定见方案 §1.3（慕课/任务只属于知识库、删 `/wikis`、输入框圆角 10、AI 页面暂不出稿），设计稿与后端事实的 5 处冲突及处理见 §1.4。两份实拍核对报告：**`UI检查报告.md`（2026-09-16）**：31 块屏幕画板全部用真实浏览器实拍、与画板同几何裁剪后并排比对的结果，含 21 高 / 24 中 / 11 低的发现清单、路由与动作走查、以及一条重要结论——**多数发现不在附录 A 的 162 条里**（卡片外壳、H1 字阶、列宽、表格列数、列表列头等属于"画板上有、图例没编号"的盲区），逐项修复清单见 `docs/changelist/2026-09-16-ui-audit-fixes.md`；**`2026-09-19-移动端设计还原度核对报告.md`**：对**线上** `/m/*` 在 390×844 下的逐页核对（结论是视觉还原度中等、尚未达标），实拍证据在同名目录 `mobile-audit-2026-09-19/`，**该批 V01–V22 已于 2026-09-20 全部修复并经真实浏览器逐页复验**（含两条核对清单外的追加修复：移动端分段控件全圆化、搜索设置行图标映射），逐文件清单见 `docs/changelist/2026-09-20-mobile-audit-fixes.md`。配套审计脚本 `apps/web/scripts/ui-audit-{capture,zoom}.mjs`（前者修掉了原 `ui-supplement-compare.mjs` 未切换主题、深色截图恒等于浅色的问题）
- `docs/changelist/` — 各批改动的逐文件审计清单；`README.md` 是编写规范与命名规则（`YYYY-MM-DD-<slug>.md`）
- `apps/cli/README.md` — CLI 的构建、环境变量、凭据安全与测试命令
- `.claude/skills/anynote-*` — 给 Claude Code 的 CLI / 笔记配方 / 仓库操作手册（`anynote-cli` 的 `reference/commands.md` 是生成物）
- `docs/collab-persistence/COLLAB_PERSISTENCE_PLAN.md` — 协同服务落库方案（路线 B，**v1.3，2026-09-25，M14.P、M14.0–M14.5、M14.7 已实施，M14.6 待生产灰度观察一周后执行**，分支 `feat/collab-server-persist`）：协同服务开房时从 note 服务内部端点（`GET/PUT /notes/{id}/collab-snapshot`，`@InnerAuth`）加载与原子写回，Y 状态存 `n_note_collab_state`，浏览器不再发保存请求；hello / ACK / 谱系不符（消息类型 100）、关闭码 4409 / 4426 / 4404、IndexedDB 本地副本、2 秒确认宽限、闲置断开、Redis 外部写入即时合并。开关 `COLLAB_SERVER_PERSIST`（默认关，先发前端再开），内部调用密钥改为可配置 `ANYNOTE_INTERNAL_SECRET`（Java 与 collab 共用）。附录 E 是单人模式 8 处缺陷（已修），附录 H 是实施记录：拍板结论、M14.0 性能数据、与方案的偏差（分支 C 谱系确定化、同谱系按 Y 状态合并、**公开 PATCH 改为原子比较且版本号严格递增**）、端到端发现并修复的缺陷（含 M13 遗留的「协同降级后编辑不保存」）。已知限制：正文列 `TEXT` 上限 64KB（R13）。逐文件清单见 `docs/changelist/2026-09-25-collab-server-persistence.md`
- `docs/collab/notes-collab-merge-plan.md` — 笔记协同合并方案（**v2.0 简化稿，2026-09-21，M13.0–M13.5 已实现并 `--no-ff` 合并 `dev`**（分支 `feat/notes-collab-merge`），取代 v1.0 草案）：把 `/docs` 协同文档并入知识库笔记——房间改 `note:<noteId>`、令牌绑定房间与只读、真相源收敛回 MySQL、note 房间不落盘、**每个客户端各自保存（不选 leader，A0409 走覆盖式重发）**、灰度用环境变量而非数据库列、`/docs` 直接退役；里程碑 M13.0-M13.5，逐文件清单见 `docs/changelist/2026-09-21-notes-collab-merge.md`。§1.4 记了一个开工前必修的既有缺陷（`getNotePermissions` 只读成员分支），§13 记了 v1.0 被砍掉的设计与理由（type 5 选举、`.ver` 仲裁、服务端权威写回、迁移向导）。实施期间另发现并修掉三个方案未覆盖的缺陷（**协同模式下编辑器正文恒为空**、移动端协同态不可见、移动工作台第三格死链），见该清单「审计要点」6–7。**2026-09-21 复核后另修四处冷启动缺陷**（分支 `fix/notes-collab-cold-start`，已 `--no-ff` 合并 `dev`）：两端同时打开冷房间时双方互相让路导致空白正文并在打字时覆盖库里正文（注入守卫改确定性选举 + 正文就位前编辑器只读）、注入正文逃过保存过滤导致「打开老笔记即改写」、协同保存正文落后一次击键、`collab-grant` 向任意登录用户泄露笔记标题与更新时间；同批登记了一个**未解前置缺口**——`createNote` 硬编码 `permissions="70000"` 且全仓没有修改笔记权限的端点，所以「两位库成员共编同一笔记」目前拿不到，协同只能同一用户多端使用。逐文件清单见 `docs/changelist/2026-09-21-notes-collab-coldstart-fixes.md`，方案 D4 / §7.3 / §7.4 / §9 / §11 已同步订正
- `docs/refactor/REFACTOR_PLAN.md` / `FRONTEND_REFACTOR_PLAN.md` / `FRONTEND_MILESTONES.md` — 重构决策与执行计划
- `docs/refactor/TASKS.md` — Phase 级进度与未完成项
- `docs/backend-security-inventory.md` — 后端安全配置清单

## 文档维护约定

CLAUDE.md 不是事实源，而是 **指针 + 约束集合**。具体规范分散在 `README.md`、`docs/refactor/*`、`.claude/context/*` 等文件，本文件通过链接 / 路径引用它们。

**修改或删除任何文档前的强制流程**：

1. 在本仓库根全文搜索目标文件名是否被 `CLAUDE.md` 引用（`grep -n '<filename>' CLAUDE.md`），尤其检查"上下文文档导航"、"提交与分支"、"关键架构约束"、"开发环境启动" 几节。
2. 若有引用：**必须同步修改 CLAUDE.md** 的对应位置（更新路径、改写概要、或移除指针）。**不允许出现 CLAUDE.md 指向已不存在 / 已重命名 / 已重写内容的悬空引用**。
3. 跨文件重命名（如 `infra/.env` → `infra/.env.idea`）同样属于"修改文档"语义：先 `grep -rn 'old-path' CLAUDE.md README.md docs/ .claude/`，把所有相关引用一起改完再提交。
4. 删除文档前确认它**没有**被 `CLAUDE.md` 引用；若有引用，先在 CLAUDE.md 里删掉对应行 / 用新文件替换，再提交"docs: remove ..."。

该约定与"Git 提交粒度"不冲突——文档同步改动属于同一逻辑单元，**可以与触发它的代码 / 文档改动放在同一个 commit**（CLAUDE.md 改动 + 被引用文件改动 = 一个原子 commit），但跨语言 / 跨服务的代码部分仍要单独拆分。

## 提交与分支

**Git 规约的单一来源是 [`README.md` 的「Git 工作流」节](./README.md#git-工作流)**。提交前请遵守该节定义的：

- 分支模型（`main` ← `dev` ← `phase/*` / `feat/*` / `fix/*` / `docs/*` / `chore/*`）
- Conventional Commits 格式 + type/scope 取值
- **Commit message 一律用中文**撰写描述与 body（`type` / `scope` 保持英文，技术名词保留原文）
- 提交粒度（一次只动一个 service / package，跨语言不混）
- Commit message 约定（**禁止 `Co-Authored-By` trailer**，包含 AI 助手署名）
- 版本 Tag 策略（`v0.X.0` 对应 Phase 完成点）
- 禁止操作清单（不直接 push `main`、不 force push、不提交生成文件 等）

## 禁止清单（代码与架构）

> Git 操作禁忌见 [`README.md` Git 工作流 → 禁止操作清单](./README.md#git-工作流)。

- ❌ 手改 `packages/api-client/src/` 下任何生成文件
- ❌ 改任何 `package.json` 的依赖后不提交同步过的 `pnpm-lock.yaml`（`pnpm install --lockfile-only`）。宿主机侧单测 / typecheck / build / E2E 用的都是已装好的 `node_modules`，**只有干净安装才读 lockfile**——漏同步在本地一路绿灯，直到 `infra/Dockerfile.web` 的 `pnpm install --frozen-lockfile` 报 `ERR_PNPM_OUTDATED_LOCKFILE` 才发现镜像构建不出来。CI 目前没有门禁卡这一条，改依赖后请手动跑一次 `docker compose --env-file <空文件> -f infra/docker-compose.yaml -f infra/docker-compose.dev.yaml build anynote-web`
- ❌ Controller 用旧的 Springfox 注解（`@Api` / `@ApiOperation` / `@ApiModelProperty`）
- ❌ Java 用 `Map<String, Object>` 承载请求、响应、事件或落库数据（应定义具体的 BO / DTO / VO；确需使用须事先确认）
- ❌ Feign `FallbackFactory` 中抛异常（应 `return ResData.error(...)`）
- ❌ `return null` 占位未实现端点（应 `throw new NotImplementedException(...)`）
- ❌ 在 `application.yml` 改运行时配置（应改 Nacos）
- ❌ 新前端用 Milkdown / Wangeditor / Vditor / Muya（统一 TipTap）
- ❌ 前端新增或恢复原生 `<select>` / `<option>`（统一 `@/components/ui/select`，弹层测试与深浅色验收见「前端 → 下拉框与弹层」）
- ❌ 前端手写 fetch / axios 直调后端（必须走 `@anynote/api-client` + BFF 代理）
- ❌ 前端把 token 写到 `document.cookie` / localStorage / sessionStorage（必须 httpOnly Cookie）。**例外一**：`apps/web/src/lib/desktop/bridge.ts` 的桌面壳场景，由里程碑 M8.2 授权，且写入前校验确实处在 Tauri 壳中。**例外二**：`apps/cli` 把凭据写 `<configDir>/credentials.json`（POSIX 0600，Windows 无等价保护），由 `.claude/openspec/changes/2026-09-12-cli-credential-storage.md` 授权——CLI 没有 Cookie jar，且刷新必须走跨进程文件锁；不想落盘用 `ANYNOTE_TOKEN`
- ❌ CLI 命令改动后不重新生成 `docs/cli/COMMANDS.md` 与 `.claude/skills/anynote-cli/reference/commands.md` 就提交（`pnpm --filter @anynote/cli manifest:write`，CI 的 `cli` job 会卡 diff）
- ❌ 手改 `apps/cli/src/bundled.ts`（它是 `.claude/skills/anynote-{cli,notes}` 的**构建期快照**，由 `pnpm --filter @anynote/cli build` 生成、CI 卡 diff；要改 skill 就改 `.claude/skills/` 下的源文再重新构建）
- ❌ 在 `apps/cli/src/version.ts` 再写一份版本号字面量（版本号只在 `package.json` 写一次，`version.ts` 是 `bundled.ts` 的再导出；构建脚本会拒绝第二份副本）
- ❌ 在纯 Web 部署里配置 `DESKTOP_EXCHANGE_KEY`（那是把真实 Token 交给 JS 的开关，不配即关闭）
- ❌ 静态引入重依赖（编辑器整包、yjs / y-websocket、pdfjs、ReactFlow）——一律 `dynamic(..., { ssr: false })`，改完跑 `pnpm --filter web bundle:budget` 确认没顶出首屏预算（桌面 310KB / `/m/*` 250KB；上调依据见 `apps/web/scripts/lib/bundle.mjs` 的 `DEFAULT_BUDGETS` 注释）
- ❌ 新增 / 修改 Service、工具类、前端 hook、BFF Route Handler 后不写单元测试就提交（见[「测试要求」](#测试要求强制)）
- ❌ 只为凑覆盖率写"调一次断言不报错"的空测试；断言必须覆盖实际业务分支与异常路径
- ❌ 修 bug 时不先写复现用例直接改代码
- ❌ 用英文写 commit message 的描述与 body（`type` / `scope` 除外，见[「提交与分支」](#提交与分支)）
