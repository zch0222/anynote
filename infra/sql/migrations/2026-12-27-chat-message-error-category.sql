-- 2026-12-27 助手消息记录运行失败类别
--
-- 用途：a_chat_message 新增运行失败类别，刷新会话后仍能按原因提示；已有消息保持为空。
--
-- 幂等：ADD COLUMN 无 IF NOT EXISTS 语法，重复执行前先确认列不存在。

ALTER TABLE `a_chat_message`
  ADD COLUMN `error_category` varchar(64) DEFAULT NULL
    COMMENT 'Agent 运行失败类别' AFTER `outcome`;
