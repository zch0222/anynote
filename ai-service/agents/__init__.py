"""版本化 Agent 契约。

@author 称霸幼儿园
"""

from agents.knowledge_retrieval.agent import load_knowledge_retrieval_agent
from harness.models import AgentDefinition


def load_agent(name: str) -> AgentDefinition:
    """按名称加载 Agent 契约。

    :param name: Agent 名称
    :return: Agent 定义
    """
    if name != "knowledge-retrieval":
        raise ValueError(f"unknown agent: {name}")
    return load_knowledge_retrieval_agent()
