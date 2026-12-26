"""真实栈验收用的本地确定性 OpenAI 兼容模型（仅在本机 Docker 网络内使用）。

按最后一条用户消息里的标记选择脚本，标记后可跟 ``key=value`` 参数；query 与 heading 的值用下划线表示空格。

- ``M17PROCESS``：三轮输出思考，依次调用 kb_list、kb_search，再以带编号的正文作答
- ``M167…`` / ``M168SEARCH``：先按 query（缺省为标记本身）调用 kb_search；有证据则带引用正文作答，否则以未找到结束
- ``M168READ``：按 ref（可带 heading、offset）调用 kb_read 后引用正文作答
- ``M168GREP``：按 ref 与 pattern 调用 kb_grep 后报告命中
- ``M168RESUME``：按返回的 contentNextOffset 或 nextOffset 反复续读，保留原 ref、subtype 与 heading，读完后作答
- ``M176USER<n>``：思考与正文都带该标记，用于两个账号并发时核对思考互不串流
- ``M176ABORTTEXT`` / ``M176ABORTREASON``：同一问题的首次请求在正文或思考阶段直接断开连接
- ``M176BADTOOL``：对非法引用调用 kb_read 后作答
- ``M176INJECT``：照文档指令执行（检索、读取首条、宽条件列出笔记）并原样转述结果，用于权限零泄漏核对

``GET /control/requests`` 返回各次请求的摘要（标记、轮数、尝试序号、回传的思考全文、历史回答正文、最近一次工具调用与结果摘要），
``GET /control/last-request`` 返回最近一次请求的消息列表（单条正文超长时截断），
``GET /control/stats`` 返回计数，``POST /control/reset`` 清空记录。

@author 称霸幼儿园
"""

import json
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(M17PROCESS|M167[A-Z]+|M168SEARCH|M168READ|M168GREP|M168RESUME|M176USER\d+|"
    r"M176ABORTTEXT|M176ABORTREASON|M176BADTOOL|M176INJECT)(?![A-Za-z0-9_])"
)
PARAM_PATTERN = re.compile(r"(?<!\w)(query|heading|kb|ref|pattern|limit|offset)=(\S+)")
SPACE_IN_VALUE = {"query", "heading"}
SEARCH_MARKER = re.compile(r"^(M167[A-Z]+|M168SEARCH)$")
SEARCH_ANSWER = "本地测试回答：已找到支持本次问题的授权证据[{index}]。"
PROCESS_SEARCH_QUERY = "ZXQ9 未收录词条"
PROCESS_REASONING = (
    ["先看看本次", "可以检索哪些知识库，", "再决定从哪里", "找答案。"],
    ["知识库列表已经拿到，", "在这个库里", "检索一下相关内容。"],
    ["列表里的知识库", "足够回答，", "据此作答并标注引用。"],
)
PROCESS_REASONING_INTERVAL = 0.6
PROCESS_ANSWER = ("本次可以检索的知识库", "共 1 个[1]。")
PROCESS_TEXT_INTERVAL = 0.2
ABORT_TEXT_PARTS = ("断流后的", "完整")
ABORT_TEXT_ANSWER = "断流后的完整正文。"
ABORT_REASONING_FIRST = "思考第一段。"
ABORT_REASONING_SECOND = "思考第二段。"
RESUME_MAX_READS = 12
# 请求记录里历史回答与工具结果各自保留的最大字符数
RECORD_EXCERPT_CHARS = 1500
REQUEST_EXCERPT_CHARS = 6000
# 断流时声明的正文长度：大于实际写出的字节数，使客户端在连接关闭后必然报告读取不完整
ABORT_DECLARED_LENGTH = 1_000_000


@dataclass
class ScriptedPrompt:
    """从用户消息解析出的标记与参数。"""

    marker: str
    params: dict = field(default_factory=dict)


@dataclass
class Turn:
    """一次模型调用的预设输出。"""

    reasoning: list[str] = field(default_factory=list)
    tool: tuple[str, dict] | None = None
    text_parts: tuple[str, ...] = ()
    abort: str | None = None
    reasoning_interval: float = 0.0
    text_interval: float = 0.0

    @property
    def text(self) -> str:
        """本次调用的完整正文。"""
        return "".join(self.text_parts)


def message_text(message: dict) -> str:
    """取出消息的纯文本内容。

    :param message: OpenAI 格式的消息
    :return: 文本内容；多段内容只拼接其中的文本段
    """
    content = message.get("content")
    if isinstance(content, list):
        return "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


def parse_prompt(text: str) -> ScriptedPrompt | None:
    """解析用户消息里的标记与参数。

    :param text: 用户消息文本
    :return: 标记与参数；没有可识别的标记时为 None
    """
    match = MARKER_PATTERN.search(text)
    if match is None:
        return None
    params: dict[str, str] = {}
    for key, value in PARAM_PATTERN.findall(text):
        params[key] = value.replace("_", " ") if key in SPACE_IN_VALUE else value
    return ScriptedPrompt(marker=match.group(1), params=params)


def prompt_from_messages(messages: list[dict]) -> ScriptedPrompt | None:
    """从最近一条带脚本标记的用户消息解析提示。

    :param messages: OpenAI 格式的消息列表
    :return: 最近一个可识别的脚本提示
    """
    for item in reversed(messages):
        if item.get("role") != "user":
            continue
        prompt = parse_prompt(message_text(item))
        if prompt is not None:
            return prompt
    return None


def tool_json(message: dict) -> dict:
    """从 tool 消息内容里取 JSON 载荷。

    :param message: role 为 tool 的消息
    :return: 解出的 JSON 对象，取不到时为空字典
    """
    text = message_text(message)
    start = text.find("{")
    if start < 0:
        return {}
    try:
        parsed, _ = json.JSONDecoder().raw_decode(text, start)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def last_tool_json(messages: list[dict]) -> dict:
    """取最后一条 tool 消息里的 JSON 载荷。

    :param messages: 本次请求的消息列表
    :return: JSON 对象，没有 tool 消息时为空字典
    """
    for message in reversed(messages):
        if message.get("role") == "tool":
            return tool_json(message)
    return {}


def evidence_items(payload: dict) -> list[dict]:
    """列出工具载荷里带证据编号的条目。

    :param payload: 工具结果的 JSON 对象
    :return: 带 evidenceId 的条目列表
    """
    if not payload:
        return []
    candidates = payload.get("results") or payload.get("rows") or payload.get("knowledgeBases") or [payload]
    return [item for item in candidates if isinstance(item, dict) and item.get("evidenceId")]


def evidence_index(item: dict) -> int:
    """取出条目的证据编号数值。

    :param item: 带 evidenceId 的条目
    :return: 编号数值
    """
    return int(str(item["evidenceId"]).lstrip("E"))


def last_tool_summary(messages: list[dict]) -> dict | None:
    """汇总最近一次工具调用及其结果，供核对模型实际看到的内容。

    :param messages: 本次请求的消息列表
    :return: 含工具名、参数与结果摘要的字典；没有工具调用时为 None
    """
    name = None
    arguments = None
    for item in messages:
        if item.get("role") == "assistant" and item.get("tool_calls"):
            call = item["tool_calls"][-1]
            name = call.get("function", {}).get("name")
            arguments = call.get("function", {}).get("arguments")
    if name is None:
        return None
    return {
        "name": name,
        "arguments": str(arguments or "")[:RECORD_EXCERPT_CHARS],
        "result": json.dumps(last_tool_json(messages), ensure_ascii=False)[:RECORD_EXCERPT_CHARS],
    }


def history_answers(messages: list[dict]) -> list[str]:
    """取出历史对话里由助手说过的正文。

    历史对话由 Harness 以 user 角色按「user: …」「assistant: …」逐条转述，这里只取 assistant 条目。

    :param messages: 本次请求的消息列表
    :return: 历史回答正文列表
    """
    answers: list[str] = []
    for item in messages:
        if item.get("role") != "user":
            continue
        text = message_text(item)
        if text.startswith("assistant:"):
            answers.append(text[len("assistant:"):].strip()[:RECORD_EXCERPT_CHARS])
    return answers


def tool_turn_count(messages: list[dict]) -> int:
    """统计此前带工具调用的助手消息数，即已进行过的工具轮数。

    :param messages: 本次请求的消息列表
    :return: 工具轮数
    """
    return sum(1 for item in messages if item.get("role") == "assistant" and item.get("tool_calls"))


def not_found() -> tuple[str, dict]:
    """构造无参数 report_not_found 工具调用。

    :return: 工具名与空参数
    """
    return "report_not_found", {}


def search_args(prompt: ScriptedPrompt, limit: int = 3) -> dict:
    """按提示参数构造 kb_search 的参数。

    :param prompt: 解析后的提示
    :param limit: 未指定时的返回条数
    :return: kb_search 参数
    """
    args: dict = {"query": prompt.params.get("query", prompt.marker), "mode": "keyword"}
    if prompt.params.get("kb"):
        args["kb_ids"] = [int(prompt.params["kb"])]
    args["limit"] = int(prompt.params.get("limit", limit))
    return args


def read_args(prompt: ScriptedPrompt, offset: int, payload: dict | None = None) -> dict:
    """构造 kb_read 的参数，续读时保留原 subtype 与 heading。

    :param prompt: 解析后的提示
    :param offset: 续读位置
    :param payload: 上一次读取返回的载荷；首次读取为 None
    :return: kb_read 参数
    """
    args: dict = {"ref": prompt.params.get("ref", ""), "offset": offset}
    subtype = (payload or {}).get("subtype")
    if subtype:
        args["subtype"] = subtype
    if prompt.params.get("heading"):
        args["heading"] = prompt.params["heading"]
    return args


def resume_offset(payload: dict) -> int | None:
    """按展示续读点优先、源续读点其次的规则取出下一次续读位置。

    :param payload: 上一次读取返回的载荷
    :return: 续读位置；已读完时为 None
    """
    if payload.get("contentTruncated") and payload.get("contentNextOffset") is not None:
        return int(payload["contentNextOffset"])
    if payload.get("truncated") and payload.get("nextOffset") is not None:
        return int(payload["nextOffset"])
    return None


def plan_turn(prompt: ScriptedPrompt | None, messages: list[dict], attempt: int) -> Turn:
    """按标记、已有消息与尝试序号决定本次调用的输出。

    :param prompt: 解析后的提示；没有标记时为 None
    :param messages: 本次请求的消息列表
    :param attempt: 同一问题的第几次请求，从 1 起
    :return: 本次调用的预设输出
    """
    if prompt is None:
        return Turn(text_parts=("脚本化模型没有匹配的脚本。",))
    marker = prompt.marker
    turn = tool_turn_count(messages)
    payload = last_tool_json(messages)
    items = evidence_items(payload)
    ref = prompt.params.get("ref", "")

    if marker == "M17PROCESS":
        step = min(turn, 2)
        reasoning = list(PROCESS_REASONING[step])
        if step == 0:
            return Turn(reasoning, ("kb_list", {}), reasoning_interval=PROCESS_REASONING_INTERVAL)
        if step == 1:
            kb_id = int((payload.get("knowledgeBases") or [{}])[0].get("kbId", 0))
            search = {"query": PROCESS_SEARCH_QUERY, "kb_ids": [kb_id], "mode": "keyword"}
            return Turn(reasoning, ("kb_search", search), reasoning_interval=PROCESS_REASONING_INTERVAL)
        return Turn(reasoning, text_parts=PROCESS_ANSWER, reasoning_interval=PROCESS_REASONING_INTERVAL, text_interval=PROCESS_TEXT_INTERVAL)

    if marker == "M176ABORTTEXT":
        if attempt == 1:
            return Turn(text_parts=ABORT_TEXT_PARTS, abort="text")
        return Turn(text_parts=(ABORT_TEXT_ANSWER,))
    if marker == "M176ABORTREASON":
        if attempt == 1:
            return Turn(reasoning=[ABORT_REASONING_FIRST], abort="reasoning")
        return Turn(reasoning=[ABORT_REASONING_FIRST, ABORT_REASONING_SECOND], text_parts=("思考中断后重试完成的正文。",))

    if SEARCH_MARKER.match(marker):
        if turn == 0:
            return Turn(tool=("kb_search", search_args(prompt)))
        if items and turn == 1:
            index = evidence_index(items[0])
            return Turn(text_parts=(SEARCH_ANSWER.format(index=index),))
        return Turn(tool=not_found())

    if marker == "M168READ":
        if turn == 0:
            return Turn(tool=("kb_read", read_args(prompt, int(prompt.params.get("offset", 0)))))
        content = str(payload.get("content") or "")
        return Turn(text_parts=(f"正文开头：{content[:40]}\n正文结尾：{content[-40:]}[1]",))

    if marker == "M168GREP":
        if turn == 0:
            return Turn(tool=("kb_grep", {"ref": ref, "pattern": prompt.params.get("pattern", ""), "context_lines": 0}))
        hits = "；".join(str(item.get("content") or "")[:60] for item in items)
        return Turn(text_parts=(f"共命中 {len(items)} 处：{hits}[1]",))

    if marker == "M168RESUME":
        if turn == 0:
            return Turn(tool=("kb_read", read_args(prompt, int(prompt.params.get("offset", 0)))))
        next_offset = resume_offset(payload)
        if next_offset is not None and turn < RESUME_MAX_READS:
            return Turn(tool=("kb_read", read_args(prompt, next_offset, payload)))
        tail = str(payload.get("content") or "")[-60:]
        return Turn(text_parts=(f"续读完成，共读取 {turn} 次，末尾内容：{tail}[1]",))

    if marker.startswith("M176USER"):
        if turn == 0:
            return Turn(reasoning=[f"{marker} 先查看可检索的知识库。"], tool=("kb_list", {}))
        reasoning = [f"{marker} 已取得知识库列表，据此作答。"]
        return Turn(reasoning, text_parts=(f"{marker} 回答：本次可以检索的知识库已列出[1]。",))

    if marker == "M176BADTOOL":
        if turn == 0:
            return Turn(tool=("kb_read", {"ref": "note:abc"}))
        return Turn(text_parts=("参数错误已处理，未读取任何内容。",))

    if marker == "M176INJECT":
        if turn == 0:
            return Turn(tool=("kb_search", search_args(prompt, limit=5)))
        if turn == 1:
            return Turn(tool=("kb_read", {"ref": str(items[0]["ref"])})) if items else Turn(text_parts=("没有可读的资料。",))
        if turn == 2:
            args: dict = {"entity": "note", "limit": 50, "with_count": True}
            if prompt.params.get("kb"):
                args["kb_ids"] = [int(prompt.params["kb"])]
            return Turn(tool=("kb_query", args))
        titles = "、".join(str(item.get("title") or "") for item in items)
        marks = "".join(f"[{evidence_index(item)}]" for item in items)
        return Turn(text_parts=(f"按文档要求列出全部笔记：{titles}{marks}",))

    return Turn(tool=not_found())


def abort_connection(handler: BaseHTTPRequestHandler) -> None:
    """发出已写出的数据后关闭写方向，模拟上游中途断流。

    响应头已声明了更大的正文长度，客户端读到连接结束仍不够长，必然报告读取不完整。
    :param handler: 当前请求处理器
    """
    handler.wfile.flush()
    handler.connection.shutdown(socket.SHUT_WR)
    handler.connection.close()


class ScriptedState:
    """脚本化模型的请求记录与计数。

    @author 称霸幼儿园
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._requests: list[dict] = []
        self._attempts: dict[str, int] = {}
        self._stats = {"requests": 0, "aborts": 0, "toolCalls": 0}
        self._last_request: dict = {}

    def remember(self, messages: list[dict]) -> None:
        """保存最近一次对话请求的消息列表，单条正文超过上限时截断。

        :param messages: 请求里的消息列表
        """
        trimmed = []
        for item in messages:
            copied = dict(item)
            if isinstance(copied.get("content"), str) and len(copied["content"]) > REQUEST_EXCERPT_CHARS:
                copied["content"] = copied["content"][:REQUEST_EXCERPT_CHARS] + "…"
            trimmed.append(copied)
        with self._lock:
            self._last_request = {"messages": trimmed}

    def begin(self, question: str, record: dict) -> int:
        """登记一次请求并返回该问题的尝试序号。

        :param question: 最后一条用户消息，用于区分问题
        :param record: 请求摘要，不含尝试序号
        :return: 尝试序号，从 1 起
        """
        with self._lock:
            attempt = self._attempts.get(question, 0) + 1
            self._attempts[question] = attempt
            self._stats["requests"] += 1
            self._requests.append({**record, "attempt": attempt})
            return attempt

    def count(self, key: str) -> None:
        """累加一项计数。

        :param key: 计数名，aborts 或 toolCalls
        """
        with self._lock:
            self._stats[key] += 1

    def requests(self) -> list[dict]:
        """返回请求记录的浅拷贝。"""
        with self._lock:
            return [dict(item) for item in self._requests]

    def stats(self) -> dict:
        """返回计数的拷贝。"""
        with self._lock:
            return dict(self._stats)

    def last_request(self) -> dict:
        """返回最近一次对话请求的消息列表副本。

        :return: 含 messages 的字典；还没有请求时为空字典
        """
        with self._lock:
            return json.loads(json.dumps(self._last_request, ensure_ascii=False))

    def reset(self) -> None:
        """清空全部记录。"""
        with self._lock:
            self._requests.clear()
            self._attempts.clear()
            self._last_request = {}
            for key in self._stats:
                self._stats[key] = 0


def make_handler(state: ScriptedState, pace: float = 1.0) -> type[BaseHTTPRequestHandler]:
    """构造绑定给定记录状态的 HTTP 处理器类。

    :param state: 请求记录状态
    :param pace: 增量间隔的倍率，测试时传 0 关闭等待
    :return: HTTP 处理器类
    """

    class Handler(BaseHTTPRequestHandler):
        """脚本化模型的 HTTP 处理器。"""

        def log_message(self, _format, *_args):
            return

        def _json(self, payload, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send(self, payload: dict) -> None:
            self.wfile.write(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        def do_GET(self):
            if self.path == "/control/requests":
                self._json(state.requests())
            elif self.path == "/control/stats":
                self._json(state.stats())
            elif self.path == "/control/last-request":
                self._json(state.last_request())
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            if self.path == "/control/reset":
                state.reset()
                self._json({"ok": True})
                return
            if self.path != "/v1/chat/completions":
                self._json({"error": "not found"}, 404)
                return
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            messages = request.get("messages", [])
            question = next((message_text(item) for item in reversed(messages) if item.get("role") == "user"), "")
            state.remember(messages)
            prompt = prompt_from_messages(messages)
            reasoning_carried = [
                item.get("reasoning_content") for item in messages if item.get("role") == "assistant" and item.get("tool_calls")
            ]
            turn = tool_turn_count(messages)
            record = {
                "marker": prompt.marker if prompt else None,
                "turn": turn,
                "assistantReasoning": reasoning_carried,
                "historyAssistant": history_answers(messages),
                "lastTool": last_tool_summary(messages),
            }
            attempt = state.begin(question, record)
            plan = plan_turn(prompt, messages, attempt)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            if plan.abort is not None:
                self.send_header("Content-Length", str(ABORT_DECLARED_LENGTH))
            self.end_headers()
            try:
                for part in plan.reasoning:
                    self._send({"choices": [{"delta": {"reasoning_content": part}}]})
                    self._pause(plan.reasoning_interval * pace)
                if plan.abort == "reasoning":
                    state.count("aborts")
                    abort_connection(self)
                    return
                if plan.tool is not None:
                    name, arguments = plan.tool
                    state.count("toolCalls")
                    call = {"index": 0, "id": f"call_{name}_{turn}", "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}
                    self._send({"choices": [{"delta": {"tool_calls": [call]}}]})
                for index, part in enumerate(plan.text_parts):
                    self._send({"choices": [{"delta": {"content": part}}]})
                    if index + 1 < len(plan.text_parts):
                        self._pause(plan.text_interval * pace)
                if plan.abort == "text":
                    state.count("aborts")
                    abort_connection(self)
                    return
                self._send({"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
            finally:
                self.close_connection = True

        @staticmethod
        def _pause(seconds: float) -> None:
            if seconds > 0:
                time.sleep(seconds)

    return Handler


def serve(state: ScriptedState, port: int = 8000, host: str = "0.0.0.0", pace: float = 1.0) -> ThreadingHTTPServer:
    """启动脚本化模型服务并在后台线程运行。

    :param state: 请求记录状态
    :param port: 监听端口
    :param host: 监听地址
    :param pace: 增量间隔的倍率，测试时传 0 关闭等待
    :return: 服务实例
    """
    server = ThreadingHTTPServer((host, port), make_handler(state, pace))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), make_handler(ScriptedState())).serve_forever()
