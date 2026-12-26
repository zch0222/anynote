"""知识检索 Agent 的版本化契约加载器。

@author 称霸幼儿园
"""

from pathlib import Path

import yaml

from agents.knowledge_retrieval.response import check_answer
from harness.models import AgentDefinition


def load_knowledge_retrieval_agent() -> AgentDefinition:
    """加载知识检索 Agent 契约、指令、核对函数与上下文策略。

    :return: 知识检索 Agent 定义
    """
    directory = Path(__file__).resolve().parent
    contract = yaml.safe_load((directory / "agent.yaml").read_text(encoding="utf-8"))
    contract["instructions"] = (directory / "instructions.md").read_text(encoding="utf-8").strip()
    contract["context_policy"] = yaml.safe_load(
        (directory / "context_policy.yaml").read_text(encoding="utf-8")
    )
    contract["check"] = check_answer
    return AgentDefinition.model_validate(contract)
