"""真实栈验收的公共操作：网关调用、运行事件流解析、数据准备、脚本化供应商容器与逻辑模型绑定的备份恢复。

只操作本机 Docker 开发栈；账号与知识库经公开接口创建，超管提升与账号删除经容器内 mysql 完成。

@author 称霸幼儿园
"""

import json
import secrets
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from clients._internal import internal_headers
from core.config import Settings

DEFAULT_GATEWAY = "http://localhost:8080"
DEFAULT_MYSQL_CONTAINER = "anynote-mysql"
DEFAULT_HARNESS_CONTAINER = "anynote-anynote-ai-harness-1"
DEFAULT_SCRIPTED_IMAGE = "anynote/anynote-ai-harness:local"
SCRIPTED_MODEL = "anynote-scripted-model"
ADMIN_ROLE_ID = 1
KB_COVER = "https://anynote.obs.cn-east-3.myhuaweicloud.com/images/knowledge_base_cover.png"
# 逻辑模型绑定里需要备份与恢复的功能字段；version 与 updateTime 由服务端维护，不参与比较
BINDING_FIELDS = ("providerKey", "model", "reasoningFormat", "reasoningPassthrough", "supportsVision", "enabled")
LOGICAL_NAMES = ("agent_main", "fast", "embedding")


class RealstackError(RuntimeError):
    """真实栈验收操作失败。"""


def parse_sse(text: str) -> list[dict]:
    """把 SSE 文本解析为事件列表。

    :param text: 响应正文
    :return: 每项含 id、event 与解析后的 data；data 不是 JSON 时保留原文
    """
    events: list[dict] = []
    current: dict[str, Any] = {"id": None, "event": None, "data": []}
    for line in text.splitlines():
        if not line:
            if current["data"]:
                raw = "\n".join(current["data"])
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = raw
                events.append({"id": current["id"], "event": current["event"], "data": payload})
            current = {"id": None, "event": None, "data": []}
            continue
        field_name, _, value = line.partition(":")
        if field_name == "data":
            current["data"].append(value[1:] if value.startswith(" ") else value)
        elif field_name in ("id", "event"):
            current[field_name] = value
    if current["data"]:
        raw = "\n".join(current["data"])
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = raw
        events.append({"id": current["id"], "event": current["event"], "data": payload})
    return events


def run_envelopes(text: str) -> list[dict]:
    """取出运行事件流里每个 data 信封。

    :param text: SSE 响应正文
    :return: 信封列表，每项含 seq、runId、ts、type、data
    """
    return [event["data"] for event in parse_sse(text) if isinstance(event["data"], dict)]


def envelopes_text(envelopes: list[dict]) -> str:
    """把事件信封里对外可见的全部文本拼成一段，供泄漏扫描。

    :param envelopes: 事件信封列表
    :return: 拼接后的文本
    """
    return json.dumps(envelopes, ensure_ascii=False)


def sql(container: str, query: str) -> list[str]:
    """经容器内 mysql 在本机开发库执行语句并返回输出行。

    :param container: MySQL 容器名
    :param query: SQL 语句
    :return: 输出行
    """
    result = subprocess.run(
        ["docker", "exec", "-i", container, "sh", "-c",
         'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot anynote -N --default-character-set=utf8mb4'],
        input=query, text=True, encoding="utf-8", capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise RealstackError(result.stderr.strip()[-400:])
    return [line for line in result.stdout.splitlines() if line.strip()]


def user_id_of(container: str, username: str) -> int:
    """按用户名查出用户标识。

    :param container: MySQL 容器名
    :param username: 用户名
    :return: 用户标识
    """
    rows = sql(container, f"SELECT id FROM sys_user WHERE username='{username}';")
    if len(rows) != 1:
        raise RealstackError(f"用户 {username} 不唯一或不存在")
    return int(rows[0])


def promote_admin(container: str, user_id: int) -> None:
    """把指定用户的角色改为系统管理员。

    :param container: MySQL 容器名
    :param user_id: 用户标识
    """
    sql(container, f"UPDATE sys_user_role SET role_id={ADMIN_ROLE_ID} WHERE user_id={user_id};")


def delete_account(container: str, user_id: int, username: str) -> None:
    """删除临时账号及其角色关系；用户名与标识必须同时对得上。

    :param container: MySQL 容器名
    :param user_id: 用户标识
    :param username: 用户名
    """
    rows = sql(container, f"SELECT id FROM sys_user WHERE id={user_id} AND username='{username}';")
    if len(rows) != 1:
        raise RealstackError(f"账号 {username}({user_id}) 不存在，拒绝删除")
    sql(container, f"DELETE FROM sys_user_role WHERE user_id={user_id}; DELETE FROM sys_user WHERE id={user_id};")


def container_network(container: str) -> str:
    """取出容器所在的第一个 Docker 网络名。

    :param container: 容器名
    :return: 网络名
    """
    result = subprocess.run(
        ["docker", "inspect", container, "--format", "{{json .NetworkSettings.Networks}}"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    networks = json.loads(result.stdout)
    if not networks:
        raise RealstackError(f"{container} 没有加入任何网络")
    return next(iter(networks))


def start_scripted_container(name: str, network: str, provider_path: str, image: str = DEFAULT_SCRIPTED_IMAGE) -> str:
    """启动脚本化模型容器并把控制端口发布到本机回环地址。

    :param name: 容器名
    :param network: 加入的 Docker 网络
    :param provider_path: 宿主机上的 scripted_provider.py 路径
    :param image: 带 Python 的镜像
    :return: 控制端口在本机回环地址上的端口号
    """
    mount = provider_path.replace("\\", "/")
    subprocess.run(
        ["docker", "run", "-d", "--name", name, "--network", network,
         "-p", "127.0.0.1::8000", "-v", f"{mount}:/srv/scripted_provider.py:ro",
         "--entrypoint", "python", image, "/srv/scripted_provider.py"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    result = subprocess.run(
        ["docker", "port", name, "8000"], check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return result.stdout.strip().rsplit(":", 1)[-1]


def remove_container(name: str) -> bool:
    """删除容器；不存在时返回 False。

    :param name: 容器名
    :return: 容器是否存在并被删除
    """
    exists = subprocess.run(["docker", "inspect", name], capture_output=True).returncode == 0
    if exists:
        subprocess.run(["docker", "rm", "-f", name], check=True, capture_output=True)
    return exists


def wait_http(url: str, timeout_s: float = 30) -> bool:
    """等待地址返回 2xx。

    :param url: 完整地址
    :param timeout_s: 最长等待秒数
    :return: 是否就绪
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=3).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


def binding_snapshot(vo: dict) -> dict:
    """从逻辑模型配置里取出需要备份的功能字段。

    :param vo: 管理端返回的逻辑模型配置
    :return: 功能字段快照
    """
    return {key: vo.get(key) for key in BINDING_FIELDS}


def binding_matches(vo: dict, snapshot: dict) -> bool:
    """判断当前逻辑模型配置的功能字段是否与快照一致。

    :param vo: 管理端返回的逻辑模型配置
    :param snapshot: binding_snapshot 产生的快照
    :return: 一致时为 True
    """
    return binding_snapshot(vo) == snapshot


def restore_body(snapshot: dict) -> dict:
    """把功能字段快照转成管理端更新接口的请求体。

    :param snapshot: binding_snapshot 产生的快照
    :return: 更新请求体
    """
    return dict(snapshot)


def scripted_provider_payload(provider_key: str, base_url: str) -> dict:
    """构造临时脚本化供应商的创建请求体。

    :param provider_key: 供应商标识
    :param base_url: 脚本化模型的 OpenAI 兼容地址
    :return: 创建请求体
    """
    return {
        "providerKey": provider_key,
        "displayName": "M16.8 本地脚本模型",
        "protocol": "openai_compatible",
        "baseUrl": base_url,
        "apiKey": "sk-local-scripted-only",
        "models": [SCRIPTED_MODEL],
        "dataEgressAllowed": True,
        "enabled": True,
        "processReasoningMaxChars": 8000,
    }


def scripted_binding(provider_key: str) -> dict:
    """构造指向脚本化供应商的 agent_main 绑定，推理格式为 reasoning_content、原样回传。

    :param provider_key: 供应商标识
    :return: 更新请求体
    """
    return {
        "providerKey": provider_key,
        "model": SCRIPTED_MODEL,
        "reasoningFormat": "reasoning_content",
        "reasoningPassthrough": "original",
        "enabled": True,
    }


@dataclass
class Account:
    """真实栈上的一个账号。"""

    username: str
    password: str
    nickname: str
    user_id: int = 0
    token: str = ""
    roles: list = field(default_factory=list)


class Gateway:
    """经网关调用公开与管理接口。"""

    def __init__(self, base_url: str = DEFAULT_GATEWAY, mysql_container: str = DEFAULT_MYSQL_CONTAINER,
                 client: httpx.Client | None = None):
        self._base_url = base_url.rstrip("/")
        self.mysql_container = mysql_container
        self._client = client or httpx.Client(timeout=httpx.Timeout(connect=5, read=150, write=30, pool=150))

    def close(self) -> None:
        """关闭底层 HTTP 客户端。"""
        self._client.close()

    def call(self, method: str, path: str, token: str | None = None, **kwargs) -> Any:
        """调用接口并校验业务信封。

        :param method: HTTP 方法
        :param path: 以 /api 开头的网关路径
        :param token: 可选访问令牌
        :return: 信封的 data；业务失败时抛 RealstackError
        """
        headers = dict(kwargs.pop("headers", {}) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = self._client.request(method, f"{self._base_url}{path}", headers=headers, **kwargs)
        try:
            envelope = response.json()
        except ValueError as error:
            raise RealstackError(f"{method} {path} HTTP {response.status_code}") from error
        if envelope.get("code") != "00000":
            raise RealstackError(f"{method} {path} {envelope.get('code')} {envelope.get('msg')}")
        return envelope.get("data")

    def envelope_code(self, method: str, path: str, token: str | None = None, **kwargs) -> str:
        """调用接口并返回业务码，用于断言被拒绝的请求。

        :param method: HTTP 方法
        :param path: 网关路径
        :param token: 可选访问令牌
        :return: 业务码
        """
        headers = dict(kwargs.pop("headers", {}) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = self._client.request(method, f"{self._base_url}{path}", headers=headers, **kwargs)
        try:
            return str(response.json().get("code"))
        except ValueError:
            return f"HTTP_{response.status_code}"

    def register(self, prefix: str) -> Account:
        """注册一个账号并登录。

        :param prefix: 用户名前缀
        :return: 账号
        """
        account = Account(
            username=f"{prefix}{secrets.token_hex(4)}",
            password=f"Aa1{secrets.token_hex(6)}",
            nickname=f"M16.8核对{prefix}",
        )
        self.call("POST", "/api/auth/register", json={
            "username": account.username, "password": account.password, "nickname": account.nickname, "sex": 0,
        })
        return self.login(account)

    def login(self, account: Account) -> Account:
        """登录并补齐访问令牌与用户标识。

        :param account: 账号
        :return: 同一账号
        """
        data = self.call("POST", "/api/auth/login", json={"username": account.username, "password": account.password})
        account.token = data["token"]["accessToken"]
        account.user_id = user_id_of(self.mysql_container, account.username)
        return account

    def run(self, token: str, body: dict, timeout_s: float = 150) -> str:
        """发起一次运行并读取完整事件流。

        :param token: 访问令牌
        :param body: 运行请求体
        :param timeout_s: 读超时秒数
        :return: SSE 响应正文
        """
        request = self._client.build_request(
            "POST", f"{self._base_url}/api/ai/v1/agent/runs",
            headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}, json=body,
            timeout=httpx.Timeout(connect=5, read=timeout_s, write=30, pool=timeout_s),
        )
        response = self._client.send(request, stream=True)
        try:
            response.read()
            return response.text
        finally:
            response.close()

    def conversation(self, token: str, conversation_id: int) -> dict:
        """读取会话详情，含按当前权限复核后的消息。

        :param token: 访问令牌
        :param conversation_id: 会话标识
        :return: 会话详情
        """
        return self.call("GET", f"/api/ai/chat/conversations/{conversation_id}", token)

    def model_snapshot_meta(self, settings: Settings | None = None) -> dict:
        """读取模型快照并去掉凭据字段。

        :param settings: 服务配置
        :return: 含版本、供应商（不含密钥）、逻辑模型与检索参数的字典
        """
        cfg = settings or Settings()
        response = self._client.get(
            f"{cfg.AI_SERVICE_URL.rstrip('/')}/internal/v1/model-providers/snapshot", headers=internal_headers(cfg),
        )
        envelope = response.json()
        if response.status_code != 200 or envelope.get("code") != "00000":
            raise RealstackError(f"模型快照读取失败 HTTP {response.status_code} {envelope.get('code')}")
        data = envelope["data"]
        return {
            "version": data.get("version"),
            "providers": [{key: value for key, value in item.items() if key != "apiKey"} for item in data.get("providers", [])],
            "logicalModels": data.get("logicalModels"),
        }
