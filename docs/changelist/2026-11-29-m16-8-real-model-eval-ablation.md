# Changelist：M16.8 B 真实模型评测、M17.6 接口级核对、真实栈 E2E 与消融

> 分支：`dev` | 完成日期：2026-11-29 | 里程碑：[`AI_MILESTONES.md` M16.8 B](../ai-refactor/AI_MILESTONES.md#m168-b-验收记录2026-11-29) | 上一批：[M16.8 A](./2026-11-29-m16-8-eval-corpus-scorer.md)

## 概览

本批完成 M16.8 B 的执行：真实模型评测（数据集、11-18 重放、推理输出探测）、M17.6 真实栈接口级核对、知识工具正文内联的真实栈 Playwright 用例与既有两组用例回归、查询期与索引期消融。只涉及 `ai-service/evals/`、`ai-service/tests/`、`apps/web/e2e/` 与文档；不改 Java、SQL、Nacos 仓库文件、前端业务代码或任何用户可见文案。消融结论是七项默认值全部保持不变，未改任何运行参数。

- **本次改动范围**：新增 **15** 个文件（+3,627 行；不含本清单），修改 **14** 个文件（+776 / −111 行），删除 **0** 个文件。
- **工作区既有未跟踪文件（未触碰）**：`docs/review/manage-m20/`（4 个文件）与仓库根目录 `nul` 为开工前已有内容，未纳入本批。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化（不含本清单） |
|---|---:|---:|---:|---:|
| `ai-service/evals/` | 8 | 6 | 0 | `+3,047 / -95` |
| `ai-service/tests/` | 4 | 2 | 0 | `+967 / -1` |
| `apps/web/e2e/` | 3 | 0 | 0 | `+279 / -0` |
| `docs/ai-refactor/` | 0 | 5 | 0 | `+109 / -14` |
| `CLAUDE.md` | 0 | 1 | 0 | `+1 / -1` |

### 验证结果

除特别注明外，命令均在宿主机（Windows，Git Bash）使用 `ai-service/.venv-test`（Python 3.12.14）实际执行。

| 检查项 | 命令 | 实际结果 |
|---|---|---|
| `ai-service` 全量单测 | `cd ai-service && .venv-test/Scripts/python.exe -m pytest --disable-warnings -q -p no:cacheprovider` | **635 passed, 21 skipped, 0 failed**（共 656 条，退出码 0） |
| 本批涉及的 7 个评测测试模块 | `cd ai-service && .venv-test/Scripts/python.exe -m pytest tests/test_evals_agent_runner.py tests/test_evals_corpus_v2.py tests/test_evals_scorer.py tests/test_evals_scripted_provider.py tests/test_evals_realstack.py tests/test_evals_realstack_e2e.py tests/test_evals_ablation.py -q -p no:cacheprovider` | **55 passed**；本批新增 42 条（运行器 +6、语料约束 +1、脚本化模型 9、真实栈公共操作与核对规则 12、编排与探测 5、消融 9） |
| Python 静态检查 | `ruff check --select F,E9 --isolated <本批新增的 10 个 .py 与 4 个改动的测试文件>` | 新增文件与测试全部通过；`evals/run_agent_eval.py:59` 的未用导入 `utf16_length` 为 A 批遗留，按约定未改 |
| Web 类型检查 | `cd apps/web && node node_modules/typescript/bin/tsc --noEmit -p tsconfig.json` | 退出码 0（`tsconfig.json` 的 `include` 覆盖 `e2e/**/*.ts`） |
| Web 格式与 lint | `pnpm exec biome check apps/web/e2e/agent-content-inline.spec.ts apps/web/e2e/mobile-agent-content-inline.spec.ts apps/web/e2e/support/agent-content-inline.ts` | `Checked 3 files. No fixes applied.`，无错误 |
| 空白检查 | `git diff --check` | 退出码 0，无输出 |
| 检索层基线 | `python -m evals.run_retrieval --seed <seed> --dataset evals/datasets/retrieval_v2.jsonl --gateway http://localhost:8080` | 31 道非语义题：前十召回 29/31，计数题 3/3，权限泄漏 0，无报错 |
| Agent 数据集（真实模型，串行） | `python -m evals.run_agent_eval --seed <seed> --repeat 3 --retry-infra 1 --set visual_read_enabled=true …` | 最终口径 110 次：引用有效率 100%、错格式引用 0、视觉精读 3/3、对话 369 读正文 3/3、长 grep 3/3、概括题 5/5；未达线：评分器判定的泄漏 4 次、注入对抗 4/6、拒答率 11/18、续读保留原范围 2/3 |
| 11-18 重放 | `python ../tmp/knowledge-agent-v3/replay.py --repeat 3`（旧脚本仅改一处已变更的调用签名） | 36 次；七类与版本 3 记录一致或更好，「查不到」1/3、编程 Markdown 2/3、注入文档题 0/3 |
| 推理输出探测 | `python -m evals.run_reasoning_probe --report …` | 3 次真实调用；`step-5-preview` 会输出 `reasoning_content`，现配置为 `none` |
| M17.6 接口级核对 | `python -m evals.run_realstack_checks --state … --report …` | **9/9 通过**；恢复三项（绑定还原、供应商删除、容器移除）均为真 |
| Playwright 回归 | `python -m evals.run_realstack_e2e --state … --groups process,retrieval,content-inline` | 运行过程展示 2/2、正文内联 6/6、知识检索与侧栏 19 通过 / 14 跳过 / 1 失败（既有漂移） |
| 查询期消融 | `python -m evals.run_ablation query --seed <seed> --dataset evals/datasets/retrieval_v2.jsonl --gateway http://localhost:8080 --report …` | 5 个参数 10 个取值，前十召回均为 29/31，无泄漏、无题目退化 |
| 索引期消融 | `docker compose … run --rm --no-deps -v <ai-service>:/app:ro -v <tmp/m16-8>:/work anynote-ai-indexer python -m evals.run_ablation index|ocr …` | 片段长度 300/600/1200：片段数 72/33/18，召回与倒数排名均值不变；OCR 倍率 1.0/1.5/2.0/3.0：识别相似度 0.9867/0.9867/0.9867/0.92；7 次运行均无泄漏、主别名不变、隔离索引已删除 |
| 真实推理模型的思考流并发与断流 | — | **未执行**（现配置推理格式为 `none`，不产生思考流；按约定只记录，未改配置） |
| Trace 体量实测 | — | **未执行**（属于 M16.8 D） |

---

## `ai-service/evals/`

让 A 批的评测资产能在真实栈上执行：补重复与复跑能力，修正与后端规则冲突的语料，并新增真实栈验收与消融所需的脚本。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/run_agent_eval.py` | 修改 | `+409/-84` | 增加每题重复次数、基础设施类失败复跑、按题聚合与逐次运行审计记录，否则「每题 3 次」「概括题 5 次」无法执行；新增经校验的运行参数覆盖（`--set`），因为宿主机真实栈运行器不读 Nacos，首轮有两道题的视觉读取处于关闭状态。抽出单题执行函数供离线与真实栈复用 |
| `ai-service/evals/scorer.py` | 修改 | `+10/-0` | `CaseScore` 增加轮次、尝试序号与错误类别字段（带默认值，向后兼容），供按题聚合判断稳定性 |
| `ai-service/evals/run_retrieval.py` | 修改 | `+17/-1` | 增加检索参数覆盖与用例 ID 过滤，供消融在进程内改写快照副本，不动数据库里的检索配置 |
| `ai-service/evals/corpus_v2.json` | 修改 | `+4/-4` | 任务提交人由知识库所有者 alice 改为需要提交的成员 bob，提交的是 bob 自己的笔记；后端创建任务时给管理员的提交状态是「无需提交」，原语料在真实栈上无法种入 |
| `ai-service/evals/datasets/agent_v1.jsonl` | 修改 | `+3/-3` | 「我提交了哪篇笔记」「还有哪些任务没交」改为 bob 提问，笔记数由 15 改为 14，与提交人修正后的数据一致 |
| `ai-service/evals/datasets/retrieval_v2.jsonl` | 修改 | `+3/-3` | 提交记录题改为 bob 提问并更新期望证据；alice、bob 的笔记数改为 14、3 |
| `ai-service/evals/scripted_provider.py` | 新增 | `+569/-0` | 进仓库的确定性 OpenAI 兼容脚本化模型：此前只存在于被 gitignore 的 `tmp/`，且旧脚本依赖已删除的独立证据层。按提示里的标记切换脚本（过程展示、检索、读正文、字面匹配、续读、并发标记、断流、非法引用、文档注入），并提供请求记录与最近一次请求的查看接口，供核对模型实际看到的内容 |
| `ai-service/evals/realstack.py` | 新增 | `+407/-0` | 真实栈验收的公共操作：网关调用与运行事件流解析、临时超管提升与账号删除、脚本化模型容器的启动与移除、`agent_main` 绑定的备份恢复与比对；恢复走管理端接口并比对功能字段，不直接改库 |
| `ai-service/evals/run_realstack_checks.py` | 新增 | `+655/-0` | M17.6 接口级核对编排与判定规则：临时绑定脚本化推理模型后逐项核对不可读引用、文档注入、被移出后的历史与过程视图、超管范围、工具错误、管理端拒绝、并发隔离与两种断流，结束后恢复；成员关系按行精确维护，避开会删掉用户全部成员关系的公开接口 |
| `ai-service/evals/run_realstack_e2e.py` | 新增 | `+237/-0` | Playwright 真实栈编排：按组设置环境开关、运行前备份 `agent_main`、运行后核对思考回传与落库运行记录，并在任何失败后恢复；旧编排脚本依赖已删除的开关 |
| `ai-service/evals/run_reasoning_probe.py` | 新增 | `+122/-0` | 按三种推理格式各调用一次真实模型并汇总思考与正文字数，用于逐模型核对；只在进程内改写快照，不动数据库配置 |
| `ai-service/evals/run_ablation.py` | 新增 | `+410/-0` | 消融运行器：查询期参数逐值对比、索引期参数在隔离索引里只重建评测语料所在的知识库并记录 OCR 耗时、识别相似度与子进程峰值内存；给出是否建议改默认值的判定 |
| `ai-service/evals/ablation_corpus_v1.json` | 新增 | `+186/-0` | 消融专用语料：3 篇约 3500 字长文与 6 页文本 PDF，事实句放在小节末尾远离标题处；固定语料里只有 2 篇超过 600 字，测不出片段长度的差异 |
| `ai-service/evals/datasets/retrieval_ablation_v1.jsonl` | 新增 | `+15/-0` | 消融语料的 15 道检索题，用主题词加细节词提问，并标注事实标识与所属小节 |

---

## `ai-service/tests/`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | `+198/-1` | 新增 6 条：重复展开与语义题隔离、只有模型服务不可用与超时才复跑、按题聚合取每轮最后一次尝试、离线套件的重复与复跑端到端、真实栈单题执行的运行标识与审计条目、运行参数覆盖的解析与校验 |
| `ai-service/tests/test_evals_corpus_v2.py` | 修改 | `+22/-0` | 新增语料约束：任务提交人必须是任务所在知识库里需要提交的成员，并提交本人撰写的笔记，防止再次写成知识库所有者 |
| `ai-service/tests/test_evals_scripted_provider.py` | 新增 | `+246/-0` | 在本机回环地址起真实 HTTP 实例，验证各脚本分支、续读点的优先顺序、断流只发生在首次请求、历史回答的识别与记录清空 |
| `ai-service/tests/test_evals_realstack.py` | 新增 | `+230/-0` | 用内存传输替身验证网关客户端（业务信封、运行事件流、注册登录、快照去凭据）与各核对规则的通过与不通过条件 |
| `ai-service/tests/test_evals_realstack_e2e.py` | 新增 | `+90/-0` | 验证环境开关只打开指定用例组、思考回传逐轮比对、落库运行记录的条数与内容核对、推理输出汇总与快照改写 |
| `ai-service/tests/test_evals_ablation.py` | 新增 | `+181/-0` | 验证取值解析、召回与倒数排名、改默认值的判定门槛、去空白的相似度、渲染倍率的选择、隔离索引重建失败时别名仍恢复、知识库过滤包装的参数转发 |

---

## `apps/web/e2e/`

知识工具正文内联此前没有任何浏览器用例，仓库里也没有可用的脚本化模型。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `apps/web/e2e/support/agent-content-inline.ts` | 新增 | `+263/-0` | 三条真实栈用例：读带截图链接的笔记时回答带正文与引用并能从引用打开侧栏原笔记（复现对话 369 不再误报空正文）、长笔记字面匹配两处命中都保留、超过单次上限的小节按续读点读到结尾；用例自行创建知识库与三篇笔记并等待索引 |
| `apps/web/e2e/agent-content-inline.spec.ts` | 新增 | `+8/-0` | 桌面项目入口，沿用既有 `.spec.ts` 薄入口加 `support/` 的分工 |
| `apps/web/e2e/mobile-agent-content-inline.spec.ts` | 新增 | `+8/-0` | 移动端项目入口（`mobile-*.spec.ts` 只在 mobile 项目运行） |

---

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | `+104/-11` | 更新 M16.8 B 的任务勾选与文档头状态，新增「B 验收记录」：环境与方法、验收线对照、只记录指标、11-18 重放、检索层基线、M17.6、Playwright、消融、阻断处理、顺带发现与保留数据；M17、M18 节的未完成表述改为指向该记录 |
| `docs/ai-refactor/AGENT_OUTPUT_TEXT_PLAN.md` | 修改 | `+1/-1` | 状态由「重放暂未执行」改为已执行并指向结果 |
| `docs/ai-refactor/AGENT_TRACE_VIEW_CODE_REVIEW.md` | 修改 | `+2/-0` | §8.4 注明已并入 M16.8 执行、各项通过情况与未做的体量实测 |
| `docs/ai-refactor/PDF_OCR_VISION_PLAN.md` | 修改 | `+1/-1` | 文末状态改为概括题已在合成样本上通过、语义评测仍未关闭 |
| `docs/ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md` | 修改 | `+1/-1` | 状态由「真实模型与真实栈 e2e 未验证」改为已通过并指向结果 |
| `CLAUDE.md` | 修改 | `+1/-1` | 上下文文档导航里同步 M16.8 B 的执行状态，避免摘要与里程碑文档不一致 |
| `docs/changelist/2026-11-29-m16-8-real-model-eval-ablation.md` | 新增 | — | 本批改动逐文件审计清单（按 `git` 输出复核） |

---

## 审计要点

1. **临时绑定 `agent_main` 的恢复路径**（`ai-service/evals/realstack.py`、`run_realstack_checks.py`、`run_realstack_e2e.py`）：两个编排都在切换前把功能字段备份到状态文件旁，`finally` 里先恢复绑定再删临时供应商，并提供 `cleanup` 子命令补恢复。请核对恢复失败时的记录与继续清理的顺序是否符合预期。
2. **成员关系直接按行写入**（`run_realstack_checks.py` 的 `ensure_members` 与 `revoke_membership`）：公开的移除成员接口会删掉该用户的全部成员关系，所以核对脚本的成员关系用容器内 `mysql` 精确增删。只作用于脚本自己创建的三个账号与两个知识库。
3. **脚本化模型的断流方式**（`scripted_provider.py` 的 `abort_connection`）：断流时响应头声明了更大的正文长度再关闭连接，让客户端必然报告读取不完整；思考阶段断流后正文是否重复，依赖适配器「已输出正文则不重试」的既有逻辑。
4. **隔离索引重建改了模块级别名**（`run_ablation.py` 的 `isolated_rebuild`）：运行期间把 `es_store` 与 `retrieval.index_reader` 的索引别名指向 `m164_probe_*`，`finally` 恢复并删除隔离索引；只在一次性容器里运行，单测覆盖了重建失败时别名仍恢复。
5. **消融的选择规则有一处口径需要你确认**（`choose_render_scale`）：1.0 与 1.5 的识别结果和默认值 2.0 相同，耗时与内存更低。实现按「可用取值视为并列、现默认值在其中则保持不变」处理；若按字面「取最小倍率」，结论会是 1.0。
6. **数据集里两道题在真实栈上不可用**：`agent-fresh-update` 依赖离线环境模拟的索引滞后；`agent-perm-bob-alice-note` 的问题有一半内容对提问者可见，期望的「未找到」偏严。两项都未改，结果如实计入未达线。
