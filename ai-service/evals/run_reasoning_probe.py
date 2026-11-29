"""逐逻辑模型推理输出探测：按三种推理格式各调用一次真实模型，记录是否解析出思考增量。

只用于核对该模型实际是否会输出思考，不改动数据库里的逻辑模型配置；快照只在进程内改写。

用法（宿主机或 Harness 容器内）::

    python -m evals.run_reasoning_probe --question 你好 --report <report.json>

@author 称霸幼儿园
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from clients.model_provider import ModelProviderClient
from core.config import HarnessRuntimeSettings, get_settings
from harness.models import ModelChunk
from models.catalog import ModelCatalogSnapshot
from models.openai_compatible import OpenAICompatibleAdapter

REASONING_FORMATS = ("reasoning_content", "reasoning", "think_tag")


def summarize_stream(chunks: list[ModelChunk]) -> dict[str, Any]:
    """把一次模型输出的分块汇总成思考字数、正文字数与用量。

    :param chunks: 模型输出的分块列表
    :return: 汇总字段
    """
    reasoning_chars = sum(len(chunk.reasoning_delta or "") for chunk in chunks)
    text_chars = sum(len(chunk.text_delta or "") for chunk in chunks)
    full_text = "".join(chunk.text_delta or "" for chunk in chunks)
    usage = next((chunk.usage for chunk in reversed(chunks) if chunk.usage), None)
    return {
        "reasoningChars": reasoning_chars,
        "reasoningDeltas": sum(1 for chunk in chunks if chunk.reasoning_delta),
        "textChars": text_chars,
        "thinkTagInText": "<think>" in full_text,
        "usage": usage.model_dump(mode="json", by_alias=True) if usage else None,
        "emitsReasoning": reasoning_chars > 0,
    }


def with_reasoning_format(snapshot: ModelCatalogSnapshot, logical_name: str, reasoning_format: str) -> ModelCatalogSnapshot:
    """返回把指定逻辑模型的推理格式改写后的快照副本。

    :param snapshot: 模型目录快照
    :param logical_name: 逻辑模型名
    :param reasoning_format: 目标推理格式
    :return: 改写后的快照副本；逻辑模型不存在时原样返回
    """
    mapping = snapshot.logical_models.get(logical_name)
    if mapping is None:
        return snapshot
    return snapshot.model_copy(update={
        "logical_models": {
            **snapshot.logical_models,
            logical_name: mapping.model_copy(update={"reasoning_format": reasoning_format}),
        }
    })


async def probe(logical_name: str, question: str) -> dict[str, Any]:
    """对指定逻辑模型按三种推理格式各调用一次。

    :param logical_name: 逻辑模型名
    :param question: 探测用的问题
    :return: 含模型标识、配置的推理格式与各格式结果的字典
    """
    settings = get_settings()
    snapshot = await ModelProviderClient(settings).snapshot()
    mapping = snapshot.logical_models.get(logical_name)
    if mapping is None or not mapping.enabled:
        raise RuntimeError(f"逻辑模型 {logical_name} 未启用")
    adapter = OpenAICompatibleAdapter()
    messages = [
        {"role": "system", "content": "你是助手，回答前先在心里想一下再作答。"},
        {"role": "user", "content": question},
    ]
    results: dict[str, Any] = {}
    for reasoning_format in REASONING_FORMATS:
        chunks = [
            chunk async for chunk in adapter.stream(
                logical_name,
                with_reasoning_format(snapshot, logical_name, reasoning_format),
                messages,
                [],
                HarnessRuntimeSettings(),
                False,
            )
        ]
        results[reasoning_format] = summarize_stream(chunks)
    return {
        "logicalModel": logical_name,
        "provider": mapping.provider,
        "model": mapping.model,
        "configuredReasoningFormat": mapping.reasoning_format,
        "configuredPassthrough": mapping.reasoning_passthrough,
        "supportsVision": mapping.supports_vision,
        "question": question,
        "formats": results,
    }


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="逐逻辑模型推理输出探测")
    parser.add_argument("--logical-model", default="agent_main")
    parser.add_argument("--question", default="你好，请用一句话介绍你自己。")
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    report = asyncio.run(probe(args.logical_model, args.question))
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
