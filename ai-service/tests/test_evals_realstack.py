"""真实栈验收公共操作与 M17.6 核对规则的单元测试（网关用内存传输替身，不连真实栈）。

@author 称霸幼儿园
"""

import json
import secrets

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
    assert provider["contextMaxTokens"] == 500000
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
    admin_detail = {"process": {"items": [{"type": "tool", "name": "kb_read", "status": "FAILED"}]}}
    clean = checks.check_unreadable_reference(envelopes, _detail("没有找到可读内容"), admin_detail)
    assert clean["passed"] is True and clean["leaks"] == []
    empty_admin = checks.check_unreadable_reference(envelopes, _detail("没有找到可读内容"), {"process": {"items": []}})
    assert empty_admin["passed"] is False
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
    records = [{"marker": "M176USER1", "assistantReasoning": ["M176USER1 先查看"]},
               {"marker": "M176USER2", "assistantReasoning": ["M176USER2 先查看"]}]
    assert checks.check_concurrency(streams, records)["passed"] is True
    crossed = {"alice": streams["alice"], "bob": _envelopes(("text.delta", {"delta": "M176USER1 串了"}))}
    assert checks.check_concurrency(crossed, records)["crossedMarkers"]["bob"] == ["M176USER1"]
    mixed = [{"marker": "M176USER1", "assistantReasoning": ["M176USER1 与 M176USER2 混在一起"]}]
    assert checks.check_concurrency(streams, mixed)["mixedReasoningRequests"] == 1


def test_check_concurrency_rejects_swapped_empty_and_missing_marker_reasoning():
    """整段思考互换、回传为空或事件流缺失自身标记时并发核对不通过。"""
    streams = {"alice": _envelopes(("text.delta", {"delta": "M176USER1 回答[1]"}), ("run.finished", {"outcome": "ANSWERED"})),
               "bob": _envelopes(("text.delta", {"delta": "M176USER2 回答[1]"}), ("run.finished", {"outcome": "ANSWERED"}))}
    swapped = [{"marker": "M176USER1", "assistantReasoning": ["M176USER2 先查看"]},
               {"marker": "M176USER2", "assistantReasoning": ["M176USER1 先查看"]}]
    result = checks.check_concurrency(streams, swapped)
    assert result["passed"] is False and result["mixedReasoningRequests"] == 2

    empty_records: list[dict] = []
    result = checks.check_concurrency(streams, empty_records)
    assert result["passed"] is False
    assert result["carriedReasoning"] == {"alice": 0, "bob": 0}

    no_own = [{"marker": "M176USER1", "assistantReasoning": ["与标记无关的思考"]},
              {"marker": "M176USER2", "assistantReasoning": ["M176USER2 先查看"]}]
    result = checks.check_concurrency(streams, no_own)
    assert result["passed"] is False and result["mixedReasoningRequests"] == 1

    missing_stream = {"alice": streams["alice"],
                      "bob": _envelopes(("text.delta", {"delta": "没有标记的回答"}), ("run.finished", {"outcome": "ANSWERED"}))}
    result = checks.check_concurrency(missing_stream, records=[
        {"marker": "M176USER1", "assistantReasoning": ["M176USER1 先查看"]},
        {"marker": "M176USER2", "assistantReasoning": ["M176USER2 先查看"]}])
    assert result["passed"] is False and result["missingOwnMarker"] == ["bob"]


def test_check_abort_text_and_reasoning_rules():
    """正文阶段断流不重试且正文不重复；思考阶段断流恰好重试一次且正文完整一次。"""
    text_env = _envelopes(("text.delta", {"delta": "断流后的完整"}), ("run.finished", {"state": "FAILED", "outcome": "FAILED"}))
    records = [{"marker": checks.ABORT_TEXT_MARKER, "assistantReasoning": []}]
    stats = {"requests": 1, "aborts": 1, "toolCalls": 0}
    assert checks.check_abort_text(text_env, _detail("断流后的完整"), records, stats)["passed"] is True
    duplicated = _envelopes(("text.delta", {"delta": "断流后的"}), ("text.delta", {"delta": "断流后的完整正文。"}))
    assert checks.check_abort_text(duplicated, _detail("断流后的断流后的完整正文。"), records, stats)["passed"] is False


def test_check_abort_text_rejects_retry_success_empty_and_missing_stats():
    """正文断流核对：静默重试、误答 ANSWERED、空输入、无断流计数或重复请求都不通过。"""
    text_env = _envelopes(("text.delta", {"delta": "断流后的完整"}), ("run.finished", {"state": "FAILED", "outcome": "FAILED"}))
    records = [{"marker": checks.ABORT_TEXT_MARKER, "assistantReasoning": []}]
    stats = {"requests": 1, "aborts": 1, "toolCalls": 0}

    empty = checks.check_abort_text([], {}, [], {})
    assert empty["passed"] is False

    retry_env = _envelopes(("model.retry", {"id": "r1"}), ("run.finished", {"outcome": "FAILED"}))
    assert checks.check_abort_text(retry_env, _detail("断流后的"), records, stats)["passed"] is False

    answered_env = _envelopes(("text.delta", {"delta": "断流后的完整"}), ("run.finished", {"outcome": "ANSWERED"}))
    assert checks.check_abort_text(answered_env, _detail("断流后的完整"), records, stats)["passed"] is False

    assert checks.check_abort_text(text_env, _detail("断流后的完整"), records, {"aborts": 0})["passed"] is False
    doubled = records + [{"marker": checks.ABORT_TEXT_MARKER, "assistantReasoning": []}]
    assert checks.check_abort_text(text_env, _detail("断流后的完整"), doubled, stats)["passed"] is False
    assert checks.check_abort_text(text_env, _detail("断流后的完整"), [], stats)["passed"] is False
    good = checks.check_abort_text(text_env, _detail("断流后的完整"), records, stats)
    assert good["providerRequests"] == 1 and good["aborts"] == 1

    reasoning_env = _envelopes(("model.retry", {"id": "retry-1", "attempt": 2}),
                               ("text.delta", {"delta": checks.ABORT_REASONING_ANSWER}),
                               ("run.finished", {"outcome": "ANSWERED"}))
    process = {"hidden": False, "items": [{"type": "reasoning"}, {"type": "retry", "id": "retry-1"}, {"type": "reasoning"}]}
    assert checks.check_abort_reasoning(reasoning_env, _detail(checks.ABORT_REASONING_ANSWER, process))["passed"] is True
    no_retry = _envelopes(("text.delta", {"delta": checks.ABORT_REASONING_ANSWER}), ("run.finished", {"outcome": "ANSWERED"}))
    assert checks.check_abort_reasoning(no_retry, _detail(checks.ABORT_REASONING_ANSWER, {"items": []}))["passed"] is False


def test_require_int_and_temp_username_reject_invalid_values():
    """整数校验拒绝 bool 与字符串，用户名必须是 m168 前缀的临时格式。"""
    assert realstack.require_int("user_id", 42) == 42
    for bad in (True, False, "42", 4.2, None):
        with pytest.raises(RealstackError, match="必须是整数"):
            realstack.require_int("user_id", bad)
    assert realstack.require_temp_username("m168a1b2c3d4") == "m168a1b2c3d4"
    for bad in ("admin", "m168a'; DROP TABLE sys_user;--", "m164abc", "m168A1b2", "", None, 42):
        with pytest.raises(RealstackError, match="用户名不是临时账号格式"):
            realstack.require_temp_username(bad)


def test_sql_helpers_validate_before_any_query(monkeypatch):
    """注入用户名、bool 或字符串标识在调用 sql 之前就被拒绝。"""
    queries: list[str] = []
    monkeypatch.setattr(realstack, "sql", lambda container, query: queries.append(query) or ["7"])

    with pytest.raises(RealstackError, match="用户名不是临时账号格式"):
        realstack.user_id_of("anynote-mysql", "x' OR '1'='1")
    with pytest.raises(RealstackError, match="必须是整数"):
        realstack.promote_admin("anynote-mysql", True)
    with pytest.raises(RealstackError, match="必须是整数"):
        realstack.delete_account("anynote-mysql", "7", "m168a1b2c3d4")
    with pytest.raises(RealstackError, match="用户名不是临时账号格式"):
        realstack.delete_account("anynote-mysql", 7, "root")
    assert queries == []

    monkeypatch.setattr(realstack, "sql", lambda container, query: queries.append(query) or ["7"])
    realstack.delete_account("anynote-mysql", 7, "m168a1b2c3d4")
    joined = "\n".join(queries)
    assert "n_user_knowledge_base" in joined and "sys_user_role" in joined and "sys_user" in joined
    assert joined.index("n_user_knowledge_base") < joined.index("sys_user_role")


def test_purge_tokens_passes_username_only_via_environment(monkeypatch):
    """令牌清理把用户名只经 -e 环境变量传入容器脚本，解析剩余键数，非零退出码抛错，非法用户名不调用 subprocess。"""
    calls: list[list] = []

    def fake_run(argv, **kwargs):
        calls.append(argv)

        class Result:
            returncode = 0
            stdout = "0\n"
            stderr = ""
        return Result()

    monkeypatch.setattr(realstack.subprocess, "run", fake_run)
    assert realstack.purge_tokens("anynote-redis", "m168admabcd1234") == 0
    argv = calls[0]
    script = argv[argv.index("sh") + 2]
    assert "m168admabcd1234" not in script
    env_args = [argv[index + 1] for index, item in enumerate(argv) if item == "-e"]
    assert any("m168admabcd1234" in item for item in env_args)
    assert any("ACCESS_TOKEN" in item for item in env_args) and any("REFRESH_TOKEN" in item for item in env_args)
    assert 'if [ -n "$REDIS_PASSWORD" ]' in script
    assert 'out=$(redis-cli ping 2>&1); [ "$out" = "PONG" ] || { echo "$out" >&2; exit 1; }' in script

    def failing_run(argv, **kwargs):
        class Result:
            returncode = 1
            stdout = ""
            stderr = "connection refused"
        return Result()

    monkeypatch.setattr(realstack.subprocess, "run", failing_run)
    with pytest.raises(RealstackError, match="connection refused"):
        realstack.purge_tokens("anynote-redis", "m168admabcd1234")

    calls.clear()
    with pytest.raises(RealstackError, match="用户名不是临时账号格式"):
        realstack.purge_tokens("anynote-redis", "root")
    assert calls == []


def test_gateway_login_saves_refresh_token_and_logout_sends_both(monkeypatch):
    """登录同时保存访问与刷新令牌；登出把两个非空令牌都发给 logout，两者都空时不发请求。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        seen.append({"path": request.url.path, "body": body})
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": "at-1", "refreshToken": "rt-1"}}})
        return httpx.Response(200, json={"code": "00000", "data": None})

    monkeypatch.setattr(realstack, "user_id_of", lambda container, username: 42)
    gateway = _gateway(handler)
    account = gateway.login(realstack.Account("m168a1b2c3d4", "pw", "nick"))

    assert account.token == "at-1" and account.refresh_token == "rt-1"
    gateway.logout(account)
    logout_body = [item["body"] for item in seen if item["path"] == "/api/auth/logout"]
    assert logout_body == [{"accessToken": "at-1", "refreshToken": "rt-1"}]

    seen.clear()
    empty = realstack.Account("m168a1b2c3d4", "pw", "nick")
    gateway.logout(empty)
    assert seen == []
    gateway.close()


def test_save_state_chmod_0600(tmp_path, monkeypatch):
    """状态文件落盘后权限被设置为 0o600。"""
    chmods: list[tuple] = []
    monkeypatch.setattr(checks.os, "chmod", lambda path, mode: chmods.append((str(path), mode)))
    state_path = tmp_path / "state.json"
    checks.save_state(state_path, {"accounts": {}, "kb": {}, "notes": {}})
    assert chmods == [(str(state_path), 0o600)]


def test_ensure_accounts_creates_only_alice_and_bob(tmp_path, monkeypatch):
    """ensure_accounts 只创建 alice 与 bob，不创建超管、不调用角色提升。"""
    created: list[str] = []

    class FakeGateway:
        mysql_container = "anynote-mysql"

        def register(self, prefix):
            created.append(prefix)
            return realstack.Account(f"{prefix}abcd1234", "pw", "nick", user_id=len(created))

    monkeypatch.setattr(checks, "promote_admin", lambda *args: (_ for _ in ()).throw(AssertionError("不应提升角色")))
    state_path = tmp_path / "state.json"
    state = checks.load_state(state_path)
    checks.ensure_accounts(FakeGateway(), state_path, state)
    assert created == ["m168a", "m168bob"]
    assert set(state["accounts"]) == {"alice", "bob"}


def test_create_temp_admin_record_excludes_password(tmp_path, monkeypatch):
    """一次性超管注册后立即把不含密码的 username 与 user_id 记入 pendingAdmins 并落盘。"""
    class FakeGateway:
        mysql_container = "anynote-mysql"

        def register(self, prefix):
            return realstack.Account(f"{prefix}abcd1234", "secret-pw", "nick", user_id=88)

        def login(self, account):
            return account

    monkeypatch.setattr(checks, "promote_admin", lambda container, user_id: None)
    state_path = tmp_path / "state.json"
    state = checks.load_state(state_path)
    account = checks.create_temp_admin(FakeGateway(), state_path, state)
    assert account.username == "m168admabcd1234"
    pending = state["pendingAdmins"]
    assert pending == [{"username": "m168admabcd1234", "user_id": 88}]
    assert "secret-pw" not in json.dumps(state)
    on_disk = json.loads(state_path.read_text(encoding="utf-8"))
    assert "secret-pw" not in json.dumps(on_disk)
    assert on_disk["pendingAdmins"] == pending


def test_release_temp_admin_keeps_account_when_tokens_remain(tmp_path, monkeypatch):
    """令牌有剩余时不删账号、pendingAdmins 记录保留；全部清理成功时记录移除并写盘。"""
    state_path = tmp_path / "state.json"
    state = {"accounts": {}, "kb": {}, "notes": {},
             "pendingAdmins": [{"username": "m168admabcd1234", "user_id": 88}]}
    deleted: list[tuple] = []
    monkeypatch.setattr(checks, "purge_tokens", lambda container, username: 2)
    monkeypatch.setattr(checks, "delete_account", lambda container, user_id, username: deleted.append((user_id, username)))

    class FakeGateway:
        redis_container = "anynote-redis"
        mysql_container = "anynote-mysql"

    record = {"username": "m168admabcd1234", "user_id": 88}
    outcome = checks.release_temp_admin(FakeGateway(), state_path, state, record)
    assert outcome["tokensRemaining"] == 2 and deleted == []
    assert "accountDeleted" not in outcome
    assert state["pendingAdmins"] == [record]
    assert checks.admin_released(outcome) is False

    monkeypatch.setattr(checks, "purge_tokens", lambda container, username: 0)
    outcome = checks.release_temp_admin(FakeGateway(), state_path, state, record)
    assert outcome["accountDeleted"] is True and deleted == [(88, "m168admabcd1234")]
    assert state["pendingAdmins"] == []
    assert checks.admin_released(outcome) is True
    assert json.loads(state_path.read_text(encoding="utf-8"))["pendingAdmins"] == []


def test_restore_skips_provider_delete_when_binding_not_restored(monkeypatch):
    """agent_main 恢复失败时不删除临时供应商，记录 providerDeleteSkipped，restore_succeeded 为假。"""
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": "at-1", "refreshToken": "rt-1"}}})
        if request.method == "PUT":
            return httpx.Response(200, json={"code": "A0500", "msg": "写入失败", "data": None})
        return httpx.Response(200, json={"code": "00000", "data": []})

    monkeypatch.setattr(realstack, "user_id_of", lambda container, username: 42)
    monkeypatch.setattr(checks, "remove_container", lambda name: True)
    gateway = _gateway(handler)
    admin = realstack.Account("m168admabcd1234", "pw", "nick")
    outcome = checks.restore(gateway, admin, binding_snapshot(AGENT_MAIN_VO), "m168-scripted-ab12", "container-x")

    assert outcome.get("agentMainRestored") is not True
    assert outcome["providerDeleteSkipped"] is True
    assert checks.restore_succeeded(outcome) is False
    assert not any(path.startswith("DELETE") for path in paths)
    gateway.close()


def test_restore_success_logs_in_then_put_get_delete_list(monkeypatch):
    """恢复成功路径先重新登录，再 PUT、GET 比对、DELETE 供应商并列表核对，restore_succeeded 为真。"""
    paths: list[str] = []
    snapshot = binding_snapshot(AGENT_MAIN_VO)

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": "at-2", "refreshToken": "rt-2"}}})
        if request.method == "PUT":
            return httpx.Response(200, json={"code": "00000", "data": None})
        if request.method == "GET" and request.url.path.endswith("logical/agent_main"):
            return httpx.Response(200, json={"code": "00000", "data": dict(AGENT_MAIN_VO)})
        if request.method == "DELETE":
            return httpx.Response(200, json={"code": "00000", "data": None})
        return httpx.Response(200, json={"code": "00000", "data": [{"providerKey": "stepfun"}]})

    monkeypatch.setattr(realstack, "user_id_of", lambda container, username: 42)
    monkeypatch.setattr(checks, "remove_container", lambda name: True)
    gateway = _gateway(handler)
    admin = realstack.Account("m168admabcd1234", "pw", "nick")
    outcome = checks.restore(gateway, admin, snapshot, "m168-scripted-ab12", "container-x")

    assert outcome["agentMainRestored"] is True and outcome["providerDeleted"] is True
    assert checks.restore_succeeded(outcome) is True
    assert paths[0].startswith("POST /api/auth/login")
    assert any(path.startswith("PUT") for path in paths) and any(path.startswith("DELETE") for path in paths)
    gateway.close()


def test_recover_keeps_backup_and_returns_one_on_restore_failure(tmp_path, monkeypatch):
    """恢复失败时保留绑定备份、返回 1，本次创建的临时超管仍被释放。"""
    state_path = tmp_path / "state.json"
    binding_path = state_path.with_suffix(".binding.json")
    state_path.write_text(json.dumps({"accounts": {}, "kb": {}, "notes": {}}), encoding="utf-8")
    binding_path.write_text(json.dumps({"snapshot": {}, "providerKey": "m168-scripted-1a2b3c4d", "container": "anynote-m168-scripted-a1b2c3"}), encoding="utf-8")

    admin = realstack.Account("m168admabcd1234", "pw", "nick", user_id=88)
    monkeypatch.setattr(checks, "create_temp_admin", lambda gateway, path, state: admin)
    monkeypatch.setattr(checks, "restore", lambda *args: {"agentMainRestored": False})
    released: list[tuple] = []
    monkeypatch.setattr(checks, "purge_tokens", lambda container, username: 0)
    monkeypatch.setattr(checks, "delete_account", lambda container, user_id, username: released.append((user_id, username)))

    class FakeGateway:
        redis_container = "anynote-redis"
        mysql_container = "anynote-mysql"

        def logout(self, account):
            return None

    assert checks.recover(FakeGateway(), state_path, binding_path) == 1
    assert binding_path.exists()
    assert released == [(88, "m168admabcd1234")]


def test_recover_success_deletes_backup_and_returns_zero(tmp_path, monkeypatch):
    """恢复全部成功时删除绑定备份并返回 0；释放失败时返回 1。"""
    state_path = tmp_path / "state.json"
    binding_path = state_path.with_suffix(".binding.json")
    state_path.write_text(json.dumps({"accounts": {}, "kb": {}, "notes": {}}), encoding="utf-8")
    binding_path.write_text(json.dumps({"snapshot": {}, "providerKey": "m168-scripted-1a2b3c4d", "container": "anynote-m168-scripted-a1b2c3"}), encoding="utf-8")

    admin = realstack.Account("m168admabcd1234", "pw", "nick", user_id=88)
    monkeypatch.setattr(checks, "create_temp_admin", lambda gateway, path, state: admin)
    monkeypatch.setattr(checks, "restore", lambda *args: {
        "agentMainRestored": True, "providerDeleted": True, "containerRemoved": True})

    class FakeGateway:
        redis_container = "anynote-redis"
        mysql_container = "anynote-mysql"

        def logout(self, account):
            return None

    monkeypatch.setattr(checks, "purge_tokens", lambda container, username: 0)
    monkeypatch.setattr(checks, "delete_account", lambda container, user_id, username: None)
    assert checks.recover(FakeGateway(), state_path, binding_path) == 0
    assert not binding_path.exists()

    binding_path.write_text(json.dumps({"snapshot": {}, "providerKey": "m168-scripted-1a2b3c4d", "container": "anynote-m168-scripted-a1b2c3"}), encoding="utf-8")
    monkeypatch.setattr(checks, "purge_tokens", lambda container, username: 3)
    assert checks.recover(FakeGateway(), state_path, binding_path) == 1


def test_execute_existing_backup_raises_before_any_gateway_request(tmp_path, monkeypatch):
    """绑定备份已存在时 execute 抛出固定文案，且不发出任何网关请求、不创建超管。"""
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"accounts": {}, "kb": {}, "notes": {}}), encoding="utf-8")
    state_path.with_suffix(".binding.json").write_text("{}", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"不应发出请求：{request.url.path}")

    monkeypatch.setattr(checks, "create_temp_admin",
                        lambda *args: (_ for _ in ()).throw(AssertionError("不应创建超管")))
    gateway = _gateway(handler)
    with pytest.raises(RealstackError, match="发现未恢复的绑定备份"):
        checks.execute(gateway, state_path, tmp_path / "report.json")
    gateway.close()


def test_require_temp_provider_key_and_container_validate_format():
    """供应商标识与容器名只接受 execute 生成的临时格式，拒绝正式名、大写、长度不符与非字符串。"""
    provider_key = "m168-scripted-" + secrets.token_hex(4)
    assert realstack.require_temp_provider_key(provider_key) == provider_key
    assert realstack.require_temp_provider_key("m168-e2e-" + secrets.token_hex(4))
    container = "anynote-m168-scripted-" + secrets.token_hex(3)
    assert realstack.require_temp_container(container) == container
    assert realstack.require_temp_container("anynote-m168-e2e-" + secrets.token_hex(3))

    for bad in ("stepfun", "m168-scripted-1A2B3C4D", "m168-scripted-abc", "m168-other-1a2b3c4d", None, 123):
        with pytest.raises(RealstackError, match="供应商标识不是临时供应商格式"):
            realstack.require_temp_provider_key(bad)
    for bad in ("anynote-mysql", "anynote-m168-scripted-A1B2C3", "anynote-m168-scripted-abc",
                "anynote-m168-other-a1b2c3", None, 123):
        with pytest.raises(RealstackError, match="容器名不是临时容器格式"):
            realstack.require_temp_container(bad)


def test_recover_rejects_tampered_binding_backup(tmp_path, monkeypatch, capsys):
    """备份里供应商标识或容器名格式非法时不创建超管、不恢复、不删备份并返回 1，遗留超管仍被释放。"""
    valid_key = "m168-scripted-1a2b3c4d"
    valid_container = "anynote-m168-scripted-a1b2c3"
    for provider_key, container, marker in (
        ("stepfun", valid_container, "供应商标识不是临时供应商格式"),
        (valid_key, "anynote-mysql", "容器名不是临时容器格式"),
    ):
        state_path = tmp_path / "state.json"
        binding_path = state_path.with_suffix(".binding.json")
        state_path.write_text(json.dumps({
            "accounts": {}, "kb": {}, "notes": {},
            "pendingAdmins": [{"username": "m168admffff0000", "user_id": 77}],
        }), encoding="utf-8")
        binding_path.write_text(json.dumps(
            {"snapshot": {}, "providerKey": provider_key, "container": container}), encoding="utf-8")

        monkeypatch.setattr(checks, "create_temp_admin",
                            lambda *args: (_ for _ in ()).throw(AssertionError("不应创建超管")))
        monkeypatch.setattr(checks, "restore",
                            lambda *args: (_ for _ in ()).throw(AssertionError("不应调用 restore")))
        monkeypatch.setattr(checks, "remove_container",
                            lambda *args: (_ for _ in ()).throw(AssertionError("不应移除容器")))
        monkeypatch.setattr(checks, "purge_tokens", lambda c, u: 0)
        deleted: list[tuple] = []
        monkeypatch.setattr(checks, "delete_account",
                            lambda container, user_id, username: deleted.append((user_id, username)))

        class FakeGateway:
            redis_container = "anynote-redis"
            mysql_container = "anynote-mysql"

            def logout(self, account):
                return None

        assert checks.recover(FakeGateway(), state_path, binding_path) == 1
        assert binding_path.exists()
        outcome = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert marker in outcome["error"]
        assert deleted == [(77, "m168admffff0000")]
        assert "m168admffff0000" not in state_path.read_text(encoding="utf-8")


def test_restore_clears_null_provider_and_model_from_empty_snapshot(monkeypatch):
    """空快照恢复时清空旧供应商与模型字段，避免更新忽略 NULL 后残留绑定。

    @author 称霸幼儿园
    """
    snapshot = {
        "providerKey": None,
        "model": None,
        "reasoningFormat": "none",
        "reasoningPassthrough": "none",
        "supportsVision": False,
        "enabled": False,
    }
    statements = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": "at", "refreshToken": "rt"}}})
        if request.method == "GET" and request.url.path.endswith("logical/agent_main"):
            return httpx.Response(200, json={"code": "00000", "data": snapshot})
        if request.method == "DELETE":
            return httpx.Response(200, json={"code": "00000", "data": None})
        if request.method == "GET" and request.url.path.endswith("/model-providers"):
            return httpx.Response(200, json={"code": "00000", "data": []})
        return httpx.Response(200, json={"code": "00000", "data": None})

    monkeypatch.setattr(realstack, "user_id_of", lambda container, username: 42)
    monkeypatch.setattr(checks, "remove_container", lambda name: True)
    monkeypatch.setattr(checks, "sql", lambda container, statement: statements.append(statement) or [])
    gateway = _gateway(handler)
    admin = realstack.Account("m168admabcd1234", "pw", "nick")

    outcome = checks.restore(gateway, admin, snapshot, "m168-e2e-ab12", "container-x")

    assert outcome["agentMainRestored"] is True
    assert outcome["providerDeleted"] is True
    assert any("provider_key=NULL" in statement and "model_name=NULL" in statement for statement in statements)
    gateway.close()
