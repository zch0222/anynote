-- 2026-12-27 模型供应商上下文总上限
--
-- 用途：a_model_provider 新增单次模型请求的上下文上限，按供应商配置；已有供应商取默认值。
--
-- 幂等：ADD COLUMN 无 IF NOT EXISTS 语法，重复执行前先确认列不存在。

ALTER TABLE `a_model_provider`
  ADD COLUMN `context_max_tokens` int NOT NULL DEFAULT 500000
    COMMENT '单次模型请求的上下文上限 token（32000..1000000）' AFTER `process_reasoning_max_chars`;
