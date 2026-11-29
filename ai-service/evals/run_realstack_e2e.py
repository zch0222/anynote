"""真实栈 Playwright 验收编排（本机 Docker 开发栈 + 宿主机 web 生产包 + 脚本化模型，不调用付费模型）。

用法（宿主机；先在 apps/web 执行生产构建并在 3107 端口启动）::

    python -m evals.run_realstack_e2e --state <state.json> --report <report.json> --groups process,retrieval,content-inline
    python -m evals.run_realstack_e2e --state <state.json> --report <report.json> --command cleanup

流程：确认 web 生产包可访问 → 备份 agent_main → 启动脚本化模型容器 → 临时注册供应商并把 agent_main 指向它
（推理格式 reasoning_content、回传 original）→ 逐组运行 Playwright 并做落库后置核对 → 无论成败都按备份恢复
agent_main、删除临时供应商与容器。每次运行创建一次性临时超管，登出并清除其 Redis 令牌后删除账号；
cleanup 用于中断后的补恢复，并释放未清完的临时超管。

@author 称霸幼儿园
"""

import argparse
import json
import os
import secrets
import subprocess
from pathlib import Path
from typing import Any

from evals.realstack import (
    DEFAULT_GATEWAY,
    DEFAULT_HARNESS_CONTAINER,
    Account,
    Gateway,
    RealstackError,
    binding_snapshot,
    container_network,
    require_int,
    scripted_binding,
    scripted_provider_payload,
    sql,
    start_scripted_container,
    wait_http,
)
from evals.run_realstack_checks import (
    PROVIDER_PATH,
    ScriptedControl,
    admin_released,
    create_temp_admin,
    load_state,
    recover,
    release_temp_admin,
    restore,
    restore_succeeded,
)
from evals.scripted_provider import PROCESS_REASONING

WEB_DIR = Path(__file__).resolve().parents[2] / "apps" / "web"
DEFAULT_BASE_URL = "http://localhost:3107"
PROCESS_MARKER = "M17PROCESS"
# 各组用例：specs 为 apps/web/e2e 下的文件，gate 为启用该组的环境变量
GROUPS: dict[str, dict[str, Any]] = {
    "process": {"specs": ["agent-process.spec.ts", "mobile-agent-process.spec.ts"], "gate": "E2E_AGENT_PROCESS",
                "expectedRuns": 2},
    "retrieval": {"specs": ["agent-retrieval.spec.ts", "mobile-agent-retrieval.spec.ts"], "gate": "E2E_AGENT_RETRIEVAL"},
    "content-inline": {"specs": ["agent-content-inline.spec.ts", "mobile-agent-content-inline.spec.ts"],
                       "gate": "E2E_AGENT_CONTENT_INLINE"},
}


def playwright_env(group: str, base_url: str, es_url: str) -> dict[str, str]:
    """构造运行一组 Playwright 用例所需的环境变量。

    :param group: 用例组名
    :param base_url: web 生产包地址
    :param es_url: 宿主机可达的检索引擎地址
    :return: 环境变量字典
    """
    if group not in GROUPS:
        raise RealstackError(f"未知的用例组：{group}")
    env = dict(os.environ)
    env.update({"E2E_BASE_URL": base_url, GROUPS[group]["gate"]: "1", "E2E_ES_URL": es_url})
    for name, spec in GROUPS.items():
        if name != group:
            env.pop(spec["gate"], None)
    return env


def run_playwright(group: str, env: dict[str, str], log_path: Path) -> int:
    """在 apps/web 下运行一组用例，输出写入日志文件。

    :param group: 用例组名
    :param env: 环境变量
    :param log_path: 日志文件路径
    :return: Playwright 退出码
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(
            ["node", "node_modules/@playwright/test/cli.js", "test", *GROUPS[group]["specs"]],
            cwd=WEB_DIR, env=env, stdout=log, stderr=subprocess.STDOUT, check=False,
        )
    return result.returncode


def process_runs(records: list[dict]) -> list[list[dict]]:
    """把过程展示脚本的请求记录按每次运行（连续三轮）切分。"""
    runs: list[list[dict]] = []
    current: list[dict] = []
    for record in records:
        if record.get("marker") == PROCESS_MARKER:
            if current and record.get("turn") == 0:
                runs.append(current)
                current = []
            current.append(record)
    if current:
        runs.append(current)
    return runs


def check_passthrough(records: list[dict]) -> dict:
    """核对过程展示脚本各轮回传的思考全文：第 1 轮不带，第 2 轮带第 1 轮，第 3 轮带前两轮。"""
    first = "".join(PROCESS_REASONING[0])
    second = "".join(PROCESS_REASONING[1])
    expected = {0: [], 1: [first], 2: [first, second]}
    runs = process_runs(records)
    complete = [run for run in runs if [item.get("turn") for item in run] == [0, 1, 2]]
    mismatches = [
        [item.get("assistantReasoning") for item in run] for run in complete
        if any(item.get("assistantReasoning") != expected[item["turn"]] for item in run)
    ]
    return {"passed": bool(complete) and not mismatches, "completeRuns": len(complete), "incompleteRuns": len(runs) - len(complete),
            "mismatches": mismatches}


def check_agent_runs(rows: list[str], expected: int | None) -> dict:
    """核对落库的运行记录：给出期望条数时同时核对条数、结果、工具调用次数与首字时间，否则只记录。

    :param rows: 查询输出的制表符分隔行，依次为运行标识、结果、工具调用次数、首字时间
    :param expected: 期望的运行条数；为 None 时只记录
    :return: 核对结果
    """
    parsed = [row.split("\t") for row in rows if row.strip()]
    well_formed = all(len(row) >= 4 and row[1] == "ANSWERED" and row[2] == "2" and row[3] != "NULL" for row in parsed)
    passed = (len(parsed) == expected and well_formed) if expected is not None else True
    return {"passed": passed, "runs": parsed, "expected": expected}


def latest_agent_run_id(container: str) -> int:
    """取出 a_agent_run 当前最大 id，没有行时为 0。

    :param container: MySQL 容器名
    :return: 最大 id
    """
    rows = sql(container, "SELECT COALESCE(MAX(id), 0) FROM a_agent_run;")
    return int(rows[0]) if rows else 0


def agent_runs_since(container: str, provider_key: str, after_id: int) -> list[str]:
    """查出指定供应商在起始 id 之后新增的运行记录行。

    :param container: MySQL 容器名
    :param provider_key: 供应商标识
    :param after_id: 本组运行前记录的最大 id
    :return: 查询输出的制表符分隔行
    """
    require_int("after_id", after_id)
    return sql(container,
               f"SELECT run_id, outcome, tool_calls, first_output_ms FROM a_agent_run "
               f"WHERE provider='{provider_key}' AND id > {after_id} ORDER BY id;")


def execute(gateway: Gateway, state_path: Path, report_path: Path, groups: list[str], base_url: str) -> int:
    """切换绑定后逐组运行 Playwright，并在结束后恢复；任何路径都释放一次性临时超管。"""
    if not wait_http(base_url, 10):
        raise RealstackError(f"web 生产包不可访问：{base_url}")
    binding_path = state_path.with_suffix(".e2e-binding.json")
    if binding_path.exists():
        raise RealstackError(f"发现未恢复的绑定备份 {binding_path}，请先执行 --command cleanup")
    state = load_state(state_path)
    report: dict[str, Any] = {"groups": {}}
    admin: Account | None = None
    try:
        admin = create_temp_admin(gateway, state_path, state)
        container = f"anynote-m168-e2e-{secrets.token_hex(3)}"
        provider_key = f"m168-e2e-{secrets.token_hex(4)}"
        snapshot = binding_snapshot(gateway.call("GET", "/api/ai/v1/admin/model-providers/logical/agent_main", admin.token))
        binding_path.write_text(json.dumps({"snapshot": snapshot, "providerKey": provider_key, "container": container},
                                           ensure_ascii=False, indent=2), encoding="utf-8")
        report.update({"bindingBefore": snapshot, "providerKey": provider_key, "container": container})
        try:
            control = ScriptedControl(start_scripted_container(
                container, container_network(DEFAULT_HARNESS_CONTAINER), str(PROVIDER_PATH)))
            if not wait_http(f"{control.url()}/control/stats", 30):
                raise RealstackError("脚本化模型未就绪")
            gateway.call("POST", "/api/ai/v1/admin/model-providers", admin.token,
                         json=scripted_provider_payload(provider_key, f"http://{container}:8000/v1"))
            gateway.call("PUT", "/api/ai/v1/admin/model-providers/logical/agent_main", admin.token, json=scripted_binding(provider_key))
            for group in groups:
                control.reset()
                before_id = latest_agent_run_id(gateway.mysql_container)
                log_path = report_path.with_name(f"{report_path.stem}-{group}.log")
                code = run_playwright(group, playwright_env(group, base_url, os.environ.get("E2E_ES_URL", "http://localhost:9200")), log_path)
                outcome: dict[str, Any] = {"playwrightPassed": code == 0, "exitCode": code, "log": str(log_path)}
                if group == "process":
                    outcome["reasoningPassthrough"] = check_passthrough(control.requests())
                outcome["agentRuns"] = check_agent_runs(
                    agent_runs_since(gateway.mysql_container, provider_key, before_id),
                    GROUPS[group].get("expectedRuns"),
                )
                report["groups"][group] = outcome
        except Exception as error:  # noqa: BLE001 - 任何失败都必须走恢复
            report["error"] = f"{type(error).__name__}: {str(error)[:300]}"
        finally:
            report["restore"] = restore(gateway, admin, snapshot, provider_key, container)
            if restore_succeeded(report["restore"]):
                binding_path.unlink(missing_ok=True)
    except Exception as error:  # noqa: BLE001 - 准备阶段的失败也记入报告并照样释放超管
        report["error"] = f"{type(error).__name__}: {str(error)[:300]}"
    finally:
        release_outcome: dict = {}
        if admin is not None:
            record = {"username": admin.username, "user_id": admin.user_id}
            try:
                release_outcome = release_temp_admin(gateway, state_path, state, record, account=admin)
            except Exception as error:  # noqa: BLE001
                release_outcome = {"username": admin.username,
                                   "error": f"{type(error).__name__}: {str(error)[:200]}"}
        report["adminRelease"] = release_outcome
        group_ok = bool(report["groups"]) and all(
            item.get("playwrightPassed") and item.get("reasoningPassthrough", {"passed": True}).get("passed")
            and item.get("agentRuns", {"passed": True}).get("passed")
            for item in report["groups"].values())
        report["passed"] = ("error" not in report and restore_succeeded(report.get("restore") or {})
                            and admin_released(release_outcome) and group_ok)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "error": report.get("error"),
                      "groups": {name: {key: value for key, value in item.items() if key in ("playwrightPassed", "exitCode")}
                                 for name, item in report["groups"].items()}, "restore": report.get("restore")},
                     ensure_ascii=False))
    return 0 if report["passed"] else 1


def cleanup(gateway: Gateway, state_path: Path) -> int:
    """按残留的绑定备份补恢复并释放未清完的临时超管账号。"""
    return recover(gateway, state_path, state_path.with_suffix(".e2e-binding.json"))


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="真实栈 Playwright 验收编排")
    parser.add_argument("--state", required=True, help="账号状态文件，与接口级核对共用")
    parser.add_argument("--report", required=True, help="报告输出路径")
    parser.add_argument("--groups", default="process,retrieval,content-inline", help="逗号分隔的用例组")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="web 生产包地址")
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY)
    parser.add_argument("--command", choices=["run", "cleanup"], default="run")
    args = parser.parse_args()
    groups = [item.strip() for item in args.groups.split(",") if item.strip()]
    unknown = [group for group in groups if group not in GROUPS]
    if unknown:
        parser.error(f"未知的用例组：{unknown}")
    state_path, report_path = Path(args.state), Path(args.report)
    gateway = Gateway(args.gateway)
    try:
        if args.command == "cleanup":
            return cleanup(gateway, state_path)
        return execute(gateway, state_path, report_path, groups, args.base_url)
    finally:
        gateway.close()


if __name__ == "__main__":
    raise SystemExit(main())
