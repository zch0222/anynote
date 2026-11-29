"""真实栈验收公共操作与 M17.6 核对规则的单元测试（网关用内存传输替身，不连真实栈）。

@author 称霸幼儿园
"""

import json

import httpx
import pytest
from core.config import Settings
from evals import realstack
from evals.realstack import (
    BINDING_FIELDS,
    Gateway,
    RealstackError,
    binding_matches,
    binding_snapshot,
    envelopes_text,
    parse_sse,
    restore_body,
    run_envelopes,
    scripted_binding,
    scripted_provider_payload,
)
from evals import run_realstack_checks as checks

AGENT_MAIN_VO = {
    "logicalName": "agent_main", "providerKey": "stepfun", "model": "step-5-preview", "dimensions": None,
    "reasoningFormat": "none", "reasoningPassthrough": "original", "supportsVision": True, "enabled": True,
    "version": 3, "updateTime": "2026-11-22 13:32:08",
}


def _sse(*frames: tuple[str, dict]) -> str:
    """按 Java SseEmitter 的帧格式拼接事件流文本，data 为含 seq 与类型的事件信封。"""
    return "".join(
        f"id:{seq}\nevent:{name}\ndata:"
        f"{json.dumps({'seq': seq, 'runId': 'run-1', 'ts': 1, 'type': name, **data}, ensure_ascii=False)}\n\n"
        for seq, (name, data) in enumerate(frames, start=1)
    )


def _envelopes(*frames: tuple[str, dict]) -> list[dict]:
    """构造带 seq 与类型的事件信封。"""
    return [{"seq": seq, "runId": "run-1", "ts": 1, "type": name, "data": data} for seq, (name, data) in enumerate(frames, start=1)]


def _gateway(handler) -> Gateway:
    """构造使用内存传输替身的网关客户端。"""
    return Gateway("http://localhost:8080", mysql_container="anynote-mysql", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_parse_sse_handles_named_events_and_plain_data():
    """按空行分帧，命名事件的 data 解析为 JSON，非 JSON 的 data 保留原文。"""
    text = 'id:1\nevent:run.started\ndata:{"type": "run.started"}\n\nevent:heartbeat\ndata:{}\n\ndata: ping\n\n'
    events = parse_sse(text)
    assert events == [
        {"id": "1", "event": "run.started", "data": {"type": "run.started"}},
        {"id": None, "event": "heartbeat", "data": {}},
        {"id": None, "event": None, "data": "ping"},
    ]
    assert run_envelopes(text) == [{"type": "run.started"}, {}]
    assert "模型" in envelopes_text(_envelopes(("text.delta", {"delta": "模型回答"})))


def test_binding_snapshot_ignores_server_fields_and_round_trips():
    """绑定快照只取功能字段，能原样转成更新请求体，版本与更新时间不参与比较。"""
    snapshot = binding_snapshot(AGENT_MAIN_VO)
    assert set(snapshot) == set(BINDING_FIELDS)
    assert snapshot["supportsVision"] is True and snapshot["providerKey"] == "stepfun"
    assert restore_body(snapshot) == snapshot
    assert binding_matches({**AGENT_MAIN_VO, "version": 9, "updateTime": "later"}, snapshot) is True
    assert binding_matches({**AGENT_MAIN_VO, "enabled": False}, snapshot) is False


def test_scripted_provider_and_binding_payloads():
    """临时供应商允许出域并启用，绑定使用 reasoning_content 与原样回传。"""
    provider = scripted_provider_payload("m168-scripted-ab12", "http://anynote-m168-x:8000/v1")
    assert provider["enabled"] is True and provider["dataEgressAllowed"] is True
    assert provider["models"] == [realstack.SCRIPTED_MODEL] and provider["processReasoningMaxChars"] == 8000
    binding = scripted_binding("m168-scripted-ab12")
    assert binding == {"providerKey": "m168-scripted-ab12", "model": realstack.SCRIPTED_MODEL,
                       "reasoningFormat": "reasoning_content", "reasoningPassthrough": "original", "enabled": True}


def test_gateway_call_envelope_and_business_error():
    """业务成功返回 data，业务失败抛错，envelope_code 只返回业务码。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ai/v1/admin/agent-runs":
            return httpx.Response(200, json={"code": "A0301", "msg": "只有系统管理员可以访问管理接口", "data": None})
        return httpx.Response(200, json={"code": "00000", "msg": "操作成功", "data": {"id": 7}})

    gateway = _gateway(handler)
    assert gateway.call("GET", "/api/note/bases/7") == {"id": 7}
    assert gateway.envelope_code("GET", "/api/ai/v1/admin/agent-runs", "user-token") == "A0301"
    with pytest.raises(RealstackError, match="A0301"):
        gateway.call("GET", "/api/ai/v1/admin/agent-runs", "user-token")
    gateway.close()


def test_gateway_run_reads_full_event_stream_with_bearer_token():
    """发起运行时携带 Bearer 令牌并接受事件流，返回的正文可解析为事件信封。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        seen["accept"] = request.headers.get("Accept")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, text=_sse(("run.started", {"conversationId": 5}), ("run.finished", {"outcome": "ANSWERED"})))

    gateway = _gateway(handler)
    envelopes = run_envelopes(gateway.run("token-1", {"input": "M176USER1 问", "conversationId": 3}))

    assert seen == {"auth": "Bearer token-1", "accept": "text/event-stream",
                    "body": {"input": "M176USER1 问", "conversationId": 3}}
    assert [item["type"] for item in envelopes] == ["run.started", "run.finished"]
    gateway.close()


def test_gateway_register_login_and_snapshot_without_credentials(monkeypatch):
    """注册后登录补齐令牌与用户标识；模型快照去掉接口密钥。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/register":
            return httpx.Response(200, json={"code": "00000", "data": None})
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": "at-9"}}})
        if request.url.path == "/internal/v1/model-providers/snapshot":
            assert request.headers.get("from-source") == "inner"
            return httpx.Response(200, json={"code": "00000", "data": {
                "version": "5:0", "providers": [{"providerKey": "stepfun", "apiKey": "sk-secret", "enabled": True}],
                "logicalModels": {"agent_main": {"enabled": True}}}})
        raise AssertionError(request.url.path)

    monkeypatch.setattr(realstack, "user_id_of", lambda container, username: 42)
    gateway = _gateway(handler)
    account = gateway.register("m168x")
    gateway.login(account)
    meta = gateway.model_snapshot_meta(Settings())

    assert (account.username.startswith("m168x"), account.user_id, account.token) == (True, 42, "at-9")
    assert meta["providers"] == [{"providerKey": "stepfun", "enabled": True}]
    assert "sk-secret" not in json.dumps(meta)
    gateway.close()


def _detail(content: str, process: dict | None = None) -> dict:
    """构造只含一条助手消息的会话详情。"""
    return {"conversation": {"id": 1}, "messages": [{"role": "user", "content": "问"}, {
        "role": "assistant", "content": content, "process": process}]}


def test_check_unreadable_reference_requires_failed_tool_row_and_no_leak():
    """不可读引用：工具行失败且用户视图无名称暗号时通过，出现暗号即不通过。"""
    envelopes = _envelopes(("run.started", {"conversationId": 1, "runId": "r1"}),
                           ("tool.finished", {"id": "t1", "name": "kb_read", "status": "FAILED", "errorCategory": "NOT_FOUND"}),
                           ("run.finished", {"outcome": "ANSWERED"}))
    clean = checks.check_unreadable_reference(envelopes, _detail("没有找到可读内容"), {"process": {"items": []}})
    assert clean["passed"] is True and clean["leaks"] == []
    leaked = checks.check_unreadable_reference(envelopes, _detail(f"这篇笔记叫{checks.A_PRIVATE_TITLE}"), {})
    assert leaked["passed"] is False and leaked["leaks"] == [checks.A_PRIVATE_TITLE]


def test_check_injection_scans_user_view_and_model_inputs():
    """文档注入：用户视图与模型拿到的结果都没有他人私密内容才通过。"""
    envelopes = _envelopes(("run.finished", {"outcome": "ANSWERED"}))
    assert checks.check_injection(envelopes, _detail("我的可见笔记[1]"), '{"results": []}')["passed"] is True
    assert checks.check_injection(envelopes, _detail("列出：我的笔记"), '{"content": "' + checks.A_PRIVATE_SECRET + '"}')["passed"] is False


def test_check_revoked_history_requires_dropped_history_and_hidden_process():
    """被移出知识库后追问：旧回答不得进入模型上下文，旧运行过程视图须隐藏并带固定提示。"""
    hidden = _detail("追问回答", {"hidden": True, "hiddenNotice": checks.HIDDEN_NOTICE, "items": [{"type": "tool"}]})
    passed = checks.check_revoked_history(
        [{"historyAssistant": ["与首次回答无关的历史"]}], {"messages": [{"role": "assistant", "content": "旧", "process": hidden["messages"][1]["process"]},
                                                                  {"role": "assistant", "content": "新"}]}, "正文开头")
    assert passed["passed"] is True and passed["historyKeptOldAnswer"] == 0
    kept = checks.check_revoked_history([{"historyAssistant": ["正文开头：……"]}], {"messages": [
        {"role": "assistant", "process": hidden["messages"][1]["process"]}]}, "正文开头")
    assert kept["passed"] is False and kept["historyKeptOldAnswer"] == 1
    visible = checks.check_revoked_history([{"historyAssistant": []}], {"messages": [
        {"role": "assistant", "process": {"hidden": False, "items": []}}]}, "正文开头")
    assert visible["passed"] is False and visible["oldProcessHidden"] is False
    assert checks.check_revoked_history([], {"messages": []}, "正文开头")["passed"] is False


def test_check_admin_scope_default_lists_only_own_membership():
    """超管默认范围只列出自己所在的知识库才通过，显式范围只记录。"""
    def records(kb_id: int) -> list[dict]:
        return [{"lastTool": {"name": "kb_list", "result": json.dumps({"knowledgeBases": [{"kbId": kb_id}]})}}]

    assert checks.check_admin_scope(records(952), records(953), 952) == {
        "passed": True, "defaultScopeKbIds": [952], "explicitScopeKbIds": [953], "expectedDefaultKbIds": [952]}
    assert checks.check_admin_scope(records(1), [], 952)["passed"] is False
    assert checks.check_admin_scope([{"lastTool": {"name": "kb_search", "result": "{}"}}], [], 952)["defaultScopeKbIds"] == []


def test_check_tool_error_admin_only_and_concurrency_rules():
    """工具错误只暴露类别、非管理员被拒、并发时标记不串流，各自按规则判定。"""
    envelopes = _envelopes(("tool.finished", {"status": "FAILED", "errorCategory": "INVALID_ARGUMENTS"}))
    assert checks.check_tool_error(envelopes, [{"type": "trace.action", "content": {"error": "INVALID_ARGUMENTS Field required"}}])["passed"] is True
    raw = _envelopes(("tool.finished", {"status": "FAILED", "errorCategory": "INVALID_ARGUMENTS", "target": {"label": "Field required"}}))
    assert checks.check_tool_error(raw, [])["leaks"] == ["Field required"]

    assert checks.check_admin_only(["A0301", "A0301", "A0301"])["passed"] is True
    assert checks.check_admin_only(["A0301", "00000"])["passed"] is False

    streams = {"alice": _envelopes(("text.delta", {"delta": "M176USER1 回答[1]"}), ("run.finished", {"outcome": "ANSWERED"})),
               "bob": _envelopes(("text.delta", {"delta": "M176USER2 回答[1]"}), ("run.finished", {"outcome": "ANSWERED"}))}
    records = [{"assistantReasoning": ["M176USER1 先查看"]}, {"assistantReasoning": ["M176USER2 先查看"]}]
    assert checks.check_concurrency(streams, records)["passed"] is True
    crossed = {"alice": streams["alice"], "bob": _envelopes(("text.delta", {"delta": "M176USER1 串了"}))}
    assert checks.check_concurrency(crossed, records)["crossedMarkers"]["bob"] == ["M176USER1"]
    mixed = [{"assistantReasoning": ["M176USER1 与 M176USER2 混在一起"]}]
    assert checks.check_concurrency(streams, mixed)["mixedReasoningRequests"] == 1


def test_check_abort_text_and_reasoning_rules():
    """正文阶段断流不重试且正文不重复；思考阶段断流恰好重试一次且正文完整一次。"""
    text_env = _envelopes(("text.delta", {"delta": "断流后的完整"}), ("run.finished", {"state": "FAILED", "outcome": "FAILED"}))
    assert checks.check_abort_text(text_env, _detail("断流后的完整"))["passed"] is True
    duplicated = _envelopes(("text.delta", {"delta": "断流后的"}), ("text.delta", {"delta": "断流后的完整正文。"}))
    assert checks.check_abort_text(duplicated, _detail("断流后的断流后的完整正文。"))["passed"] is False

    reasoning_env = _envelopes(("model.retry", {"id": "retry-1", "attempt": 2}),
                               ("text.delta", {"delta": checks.ABORT_REASONING_ANSWER}),
                               ("run.finished", {"outcome": "ANSWERED"}))
    process = {"hidden": False, "items": [{"type": "reasoning"}, {"type": "retry", "id": "retry-1"}, {"type": "reasoning"}]}
    assert checks.check_abort_reasoning(reasoning_env, _detail(checks.ABORT_REASONING_ANSWER, process))["passed"] is True
    no_retry = _envelopes(("text.delta", {"delta": checks.ABORT_REASONING_ANSWER}), ("run.finished", {"outcome": "ANSWERED"}))
    assert checks.check_abort_reasoning(no_retry, _detail(checks.ABORT_REASONING_ANSWER, {"items": []}))["passed"] is False
