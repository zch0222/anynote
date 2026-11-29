# Changelist：M16.8 B 评审修复（17 条）

> 分支：`dev` | 完成日期：2026-11-29 | 里程碑：[`AI_MILESTONES.md` M16.8 B 评审修复记录](../ai-refactor/AI_MILESTONES.md#m168-b-评审修复记录2026-11-29) | 上一批：[M16.8 B](./2026-11-29-m16-8-real-model-eval-ablation.md)

## 概览

本批修复独立评审确认的 17 条问题（评审结果在未跟踪的 `agent-review/m16-8-b/refuter.md`），均在 M16.8 B 新增的评测脚本内；复核中另发现 2 处问题，经用户确认一并修复；并按新口径更新了里程碑里的检索与消融数字。只涉及 `ai-service/evals/`、`ai-service/tests/` 与文档；不改 Java、SQL、前端或运行配置；新增 7 条经用户确认的命令行报错文案（见里程碑「评审修复记录」）。

- **本次改动范围**：新增 **1** 个文件（本清单），修改 **15** 个文件（+1,282 / −194 行），删除 **0** 个文件。
- **工作区既有未跟踪文件（未触碰）**：`agent-review/`（4 个文件）与 `docs/review/`（4 个文件）为开工前已有内容，未纳入本批。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化（不含本清单） |
|---|---:|---:|---:|---:|
| `ai-service/evals/` | 0 | 8 | 0 | `+541 / -181` |
| `ai-service/tests/` | 0 | 5 | 0 | `+691 / -6` |
| `docs/ai-refactor/` | 0 | 1 | 0 | `+49 / -6` |
| `CLAUDE.md` | 0 | 1 | 0 | `+1 / -1` |
| `docs/changelist/` | 1 | 0 | 0 | — |

### 验证结果

除特别注明外，命令均在宿主机（Windows，Git Bash）使用 `ai-service/.venv-test`（Python 3.12.14）实际执行；ruff 使用 `anaconda3/Scripts/ruff`（`.venv-test` 中没有 ruff）。

| 检查项 | 命令 | 实际结果 |
|---|---|---|
| `ai-service` 全量单测 | `cd ai-service && .venv-test/Scripts/python.exe -m pytest --disable-warnings -q -p no:cacheprovider --junitxml=../tmp/m16-8-review-fix/junit-full-2.xml` | **686 条：665 通过、21 跳过、0 失败、0 错误**（修复前基线 635 通过、21 跳过） |
| 评测相关 5 个测试模块 | `cd ai-service && .venv-test/Scripts/python.exe -m pytest tests/test_evals_agent_runner.py tests/test_evals_scripted_provider.py tests/test_evals_realstack.py tests/test_evals_realstack_e2e.py tests/test_evals_ablation.py -q -p no:cacheprovider` | **74 条全部通过** |
| 修复前复现 | 同上（改代码前） | `tmp/m16-8-review-fix/pytest-before.log` 末尾汇总 **30 条 FAILED**（逐条以 `FAILED` 开头的行计数）：27 条新增用例与 3 条按新规则改写的既有用例在旧代码上复现失败；两处顺带修复另各自先行失败（`pytest-before-offline.log` 1 条、`pytest-before-binding.log` 2 条） |
| Python 静态检查 | `ruff check --select F,E9 --isolated <13 个改动的 .py>` | 仅剩 `evals/run_agent_eval.py` 未用导入 `utf16_length`（A 批遗留，按约定未改） |
| 空白检查 | `git diff --check` | 退出码 0，无输出 |
| 令牌清理脚本实机检查 | 对 `anynote-redis` 以不存在的临时用户名调用 `purge_tokens` | 返回剩余 0，未删除任何键 |
| M17.6 接口级核对（真实栈，脚本化模型） | `cd ai-service && ES_URL=http://localhost:9200 AI_SERVICE_URL=http://127.0.0.1:9065 NOTE_SERVICE_URL=http://127.0.0.1:18091 FILE_SERVICE_URL=http://127.0.0.1:8095 .venv-test/Scripts/python.exe -m evals.run_realstack_checks --state ../tmp/m16-8-review-fix/realstack-state.json --report ../tmp/m16-8-review-fix/m176-checks.json` | **9/9 通过**；恢复三项（绑定还原、供应商删除、容器移除）均为真；临时超管 `tokensRemaining=0`、账号已删除；事后核对 Redis 无 `m168adm` 前缀令牌、库中无该前缀账号与孤儿成员关系、无残留临时供应商与容器、绑定备份已删除；`agent_main` 恢复为 `stepfun` / `step-5-preview` / `none` / `original` / 支持视觉 / 启用；断流项供应商请求 1 次、断流 1 次、结果 FAILED；并发项两个账号各带回 1 次自己的思考。执行于两处顺带修复之前，这两处（`cleanup` 与离线单题）不在本命令的执行路径上 |
| 查询期消融重跑（新口径） | 同样四个环境变量，`.venv-test/Scripts/python.exe -m evals.run_ablation query --seed ../tmp/m16-8/seed.json --dataset evals/datasets/retrieval_v2.jsonl --gateway http://localhost:8080 --report ../tmp/m16-8-review-fix/ablation-query.json` | 基线（固定为代码默认值）有期望证据的 22 题中 19 题命中、倒数排名均值 0.814；10 个取值召回均不变，仅 `rrf_k=20` 倒数排名均值 0.818；计数题 3/3，无泄漏、无退化、无报错；默认值保持不变 |
| 真实栈 Playwright 编排 | — | **未执行**（`run_realstack_e2e` 未重跑） |
| 索引期与 OCR 消融 | — | **未执行**；OCR 检索数由 `tmp/m16-8/ablation-ocr-*.json` 的逐题结果按新口径重算为 1/2，片段长度消融在新口径下不变 |

---

## `ai-service/evals/`

17 条修复的落点：临时超管全生命周期与 SQL 注入校验（#1 #12 #13 #14）、核对规则收紧（#5 #6 #10）、指标与参数口径（#2 #4 #7 #9 #11 #15 #17）、编排正确性（#3 #8 #16）；另含两处顺带修复（备份格式校验、离线单题校验对齐）。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/realstack.py` | 修改 | `+105/-3` | 新增整型与临时用户名格式校验并接入所有拼接 SQL 的入口，防止注入值进库（#14）；`delete_account` 额外删除成员关系行，不留孤儿数据（#14）；登录保存刷新令牌、新增登出与 Redis 令牌清理（先连通性检查再扫删，失败即报错，避免把连不上误判为已清零）（#12）；新增临时供应商标识与容器名格式校验，供 cleanup 拒绝被改写的备份（顺带修复） |
| `ai-service/evals/run_realstack_checks.py` | 修改 | `+276/-89` | 临时超管改为运行时创建、用完按登出→清令牌→删号顺序释放，状态文件只记用户名与标识且权限收紧，进程内只保留一份状态字典，cleanup 可恢复并释放全部遗留（#1 #13）；恢复改为先登录再比对绑定，未还原不删临时供应商，恢复未全部成功保留备份（#1）；备份已存在时在任何资源创建前拒绝执行（#1）；cleanup 先校验备份里的供应商标识与容器名，不符即拒绝执行并保留备份，避免删掉别的供应商或容器（顺带修复） |
| `ai-service/evals/run_realstack_e2e.py` | 修改 | `+88/-56` | 编排接入同一套临时超管创建/释放与恢复语义（#1 #13）；落库运行核对只数本组新增行，避免跨组串扰（#3）；过程切分按首轮判定，修复断流续跑被错并（#16） |
| `ai-service/evals/run_ablation.py` | 修改 | `+39/-18` | 召回与倒数排名只对有期望证据的题计算、截断去重后取前十、报错记未命中，新增计数题命中与报错清单（#2）；基线与变体都显式以代码默认值为底（#7）；渲染倍率只在无泄漏样本上择优并加浮点容差，无可用样本时如实返回（#11） |
| `ai-service/evals/run_agent_eval.py` | 修改 | `+12/-9` | 运行参数覆盖键必须是已知字段或别名（#4）；`read_max_chars` 经检索参数校验合入快照副本，不再绕过校验（#15）；离线单题同样改走该校验，两种执行口径一致（顺带修复） |
| `ai-service/evals/run_retrieval.py` | 修改 | `+17/-3` | 新增带键名与取值校验的检索参数覆盖函数，拒绝未知键与驼峰写法，越界值由模型校验拒绝（#9） |
| `ai-service/evals/scripted_provider.py` | 修改 | `+2/-2` | 读正文与续读脚本的首轮尊重提示里的偏移参数，使断流续读核对真正生效（#8） |
| `ai-service/evals/run_reasoning_probe.py` | 修改 | `+2/-1` | 思考标签检测改为对拼接后的完整正文判断，不再漏掉跨分片拆开的标签（#17） |

---

## `ai-service/tests/`

新增 30 条用例（全量通过数由 635 增至 665，先行失败证据见验证表），并按签名与规则变化更新 5 条既有用例。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_evals_realstack.py` | 修改 | `+432/-5` | 新增 17 条：SQL 校验拒绝注入与非法类型、令牌清理的用户名只经环境变量传入且脚本含连通性检查、登出发送双令牌、状态文件权限与不含密码、释放顺序与令牌残留不删号、恢复失败跳过删供应商、恢复成功完整路径、recover 各失败分支、备份已存在时不发任何网关请求、临时供应商标识与容器名格式校验、cleanup 拒绝被改写的备份且仍释放残留超管；并按核对规则新签名更新断流、并发、不可读引用用例（#1 #5 #6 #10 #12 #13 #14） |
| `ai-service/tests/test_evals_realstack_e2e.py` | 修改 | `+68/-0` | 新增 4 条：断流续跑的按首轮切分、落库核对只数新增行、跨分片思考标签检测、备份已存在时拒绝执行（#1 #3 #16 #17） |
| `ai-service/tests/test_evals_ablation.py` | 修改 | `+91/-1` | 新增 4 条：空期望不参与与前十截断、计数题退化与新增报错计入判定、泄漏样本剔除与浮点边界、基线以默认值为底；并更新空输入汇总与渲染倍率无可用样本两条既有用例（#2 #7 #11） |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | `+86/-0` | 新增 4 条：运行参数未知键拒绝与别名接受、检索覆盖的键与取值校验、`read_max_chars` 合入快照副本且原快照不变、离线单题越界值被拒（#4 #9 #15 及顺带修复） |
| `ai-service/tests/test_evals_scripted_provider.py` | 修改 | `+14/-0` | 新增 1 条：读正文与续读脚本尊重提示偏移参数（#8） |

---

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | `+49/-6` | 文档头更新日期说明；「检索层基线」、消融表的查询期/片段长度/OCR 三行、检索层逐题表 `overview-kb-main` 一行按新口径更新（旧值在原处注明）；新增「M16.8 B 评审修复记录」一节（拍板、修复项、验证、环境清理、未做项与顺带发现的处理） |
| `CLAUDE.md` | 修改 | `+1/-1` | 上下文文档导航里 `docs/ai-refactor/` 条目补一句指向评审修复记录，保持摘要与里程碑一致 |
| `docs/changelist/2026-11-29-m16-8-b-review-fixes.md` | 新增 | — | 本批改动逐文件审计清单（按 `git` 输出复核） |

### 环境操作（不在仓库内，经用户确认）

清理上一轮已删除的临时超管 `m168admc22d4670` 在 Redis 里残留的 23 个令牌键（20 个访问、3 个刷新），以及 `n_user_knowledge_base` 里 1 条孤儿行（用户 769、知识库 954）；先核对该用户已不存在再删除，清理后均为 0。

---

## 审计要点

1. **临时超管生命周期**（`run_realstack_checks.py` 的 `create_temp_admin` / `release_temp_admin`、`realstack.py` 的 `purge_tokens`）：顺序为登出 → 清令牌 → 令牌清零后才删号；连通性检查失败即报错，避免误判清零；状态文件只记用户名与标识。涉及安全。
2. **恢复语义变化**（`restore` / `restore_succeeded` / `recover`）：绑定比对一致前不删临时供应商；恢复未全部成功保留备份并返回 1；e2e 的 `cleanup` 现在也会删除残留临时超管（此前不删账号）。行为变更。
3. **SQL 拼接校验**（`require_int` / `require_temp_username`）与 `delete_account` 额外删除成员关系行。涉及安全、会删数据。
4. **消融指标口径变化**（`summarize_details` / `decide_default`）：里程碑数字因此从 29/31 变为 19/22、倒数排名 0.578 变为 0.814；退化判定新增计数题与新增报错，更严格。
5. **核对规则收紧**（`check_abort_text` 签名变化、`check_concurrency`、`check_unreadable_reference`）：此前能通过的异常情形现在会判失败；本次真实栈复跑仍 9/9。
6. **顺带修复的备份格式校验**（`realstack.py` 的 `require_temp_provider_key` / `require_temp_container`，`recover`）：cleanup 只会删除符合临时命名的供应商与容器，被改写的备份直接拒绝；涉及安全。另有一处经用户确认接受现状：临时超管在注册后、提权或登录完成前失败时，记录留待下次 `cleanup` 释放。
