# Changelist：评测语料的真实 OCR 用例改读产品内存上限

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-pdf-ocr-test-memory-limit.md`](./2026-12-27-pdf-ocr-test-memory-limit.md)

## 概览

`test_evals_corpus_v2.py` 的真实 OCR 用例使用解析函数默认的 512MB，识别引擎启动时内存不足而失败。只改测试，产品代码不动。

- **改动范围**：新增 **0** 个文件、修改 **2** 个文件、删除 0 个文件，合计 **+12 / −5** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 为准。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| 测试 | 0 | 1 | 0 | `+11 / -4` |
| 文档 | 0 | 1 | 0 | `+1 / -1` |

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 修复前 | `tests/test_evals_corpus_v2.py` | 真实 OCR 用例失败：`PdfParseLimitError` |
| 修复后 | 同一文件，默认线程数 | **11 passed** |
| Python 单测 | 每个测试文件一个 `pytest` 进程，默认线程数 | **882 passed / 22 skipped / 0 failed**；上一批为 881 passed / 1 failed |

## 测试

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_evals_corpus_v2.py` | 修改 | +11 / -4 | 三次真实 OCR 解析改读产品 OCR 配置的内存上限（默认 6144MB），断言不变 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/fix/AGENT_REVIEW_OPEN_ISSUES.md` | 修改 | +1 / -1 | R11 的修复结果补上本文件 |

## 审计要点

1. **断言没有放宽**：只改内存上限参数，识别文字、页数和内容形态的断言都保留。
2. **其他调用不受影响**：其余使用默认 512MB 的测试都没有开启 OCR。
3. **产品默认值未改**：`extract_pdf_sections_sync` 的默认上限仍是 512MB。
