import { randomBytes } from "node:crypto";
import { type APIRequestContext, type Page, expect, test } from "@playwright/test";
import type { ChatSession } from "../../src/features/ai/use-chat-stream";

type StreamWindow = Window & {
  __anynoteChatStreamStore?: { getState: () => { sessions: Record<string, ChatSession> } };
};

type Fixture = {
  baseId: number;
  note369Id: number;
  grepNoteId: number;
  longNoteId: number;
};

const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:3000";
const NOTE_369_TITLE = "M168 角色定制复现";
const NOTE_369_BODY =
  "# 角色定制\n\n角色定制包包含菜单、权限点与数据范围三部分，保存后立即生效。\n\n" +
  "## 界面原型截图\n\n以下为产品确认的两张原型图：\n\n" +
  "![image.png](/api/proxy/file/objects/305/redirect)\n\n![image.png](/api/proxy/file/objects/306/redirect)\n";
const RESUME_HEADING = "第一章 协议细节";
const RESUME_HEAD = "ALPHA-HEAD-001";
const RESUME_MID = "BETA-MID-002";
const RESUME_TAIL = "GAMMA-TAIL-003";

/**
 * 生成长 grep 样本：两行含目标串，其余为不含目标串的日志噪声。
 *
 * @returns 笔记正文
 * @author 称霸幼儿园
 */
function grepNoteBody(): string {
  const noise = Array.from(
    { length: 120 },
    (_, index) => `2026-11-29 INFO worker-${index} heartbeat ok`,
  ).join("\n");
  return [
    "# 超长日志样本",
    noise.slice(0, noise.length / 2),
    "2026-11-29 WARN job-a hit GREP_TARGET_991 retry scheduled",
    noise.slice(noise.length / 2),
    "2026-11-29 ERROR job-b hit GREP_TARGET_991 SHORT_HIT_773 gave up",
  ].join("\n");
}

/**
 * 生成长文样本：指定小节约为单次读取上限的 2.5 倍，开头、中段、结尾各埋一个标识。
 *
 * @returns 笔记正文
 * @author 称霸幼儿园
 */
function longNoteBody(): string {
  const paragraph = (index: number) =>
    `第 ${index} 段：协议细节说明文字，用于把小节撑过单次读取上限。\n\n`;
  const head = Array.from({ length: 80 }, (_, index) => paragraph(index + 1)).join("");
  const middle = Array.from({ length: 80 }, (_, index) => paragraph(index + 81)).join("");
  const tail = Array.from({ length: 80 }, (_, index) => paragraph(index + 161)).join("");
  return [
    "# 长文分节规范",
    `## ${RESUME_HEADING}`,
    `${RESUME_HEAD} 开头标识。\n\n${head}${RESUME_MID} 中段标识，超时阈值 45 秒。\n\n${middle}${RESUME_TAIL} 结尾标识，确认帧码 ACK-900。`,
    "## 第二章 其他约定",
    "本章与续读核对无关。",
  ].join("\n");
}

/**
 * 调用真实 BFF 并校验业务信封。
 *
 * @param request Playwright 请求上下文
 * @param method HTTP 方法
 * @param path BFF 路径
 * @param data 请求体
 * @returns 业务数据
 * @author 称霸幼儿园
 */
async function api(request: APIRequestContext, method: string, path: string, data?: unknown) {
  const response = await request.fetch(path, {
    method,
    headers: { origin: baseURL },
    ...(data === undefined ? {} : { data }),
  });
  const body = await response.json();
  expect(body.code, `${method} ${path}`).toBe("00000");
  return body.data;
}

/**
 * 创建一篇笔记并写入正文，等待它进入检索索引。
 *
 * @param request Playwright 请求上下文
 * @param baseId 知识库标识
 * @param title 标题
 * @param content 正文
 * @returns 笔记标识
 * @author 称霸幼儿园
 */
async function createNote(
  request: APIRequestContext,
  baseId: number,
  title: string,
  content: string,
) {
  const noteId = await api(request, "POST", "/api/proxy/note/notes", {
    knowledgeBaseId: baseId,
    title,
  });
  await api(request, "PATCH", `/api/proxy/note/notes/${noteId}`, { content });
  await expect
    .poll(
      async () => {
        const response = await request.post(
          `${process.env.E2E_ES_URL ?? "http://localhost:9200"}/kn_chunk/_count`,
          {
            data: { query: { bool: { filter: [{ term: { ref: `note:${noteId}` } }] } } },
          },
        );
        return (await response.json()).count ?? 0;
      },
      { timeout: 60_000, intervals: [500, 1000] },
    )
    .toBeGreaterThan(0);
  return noteId;
}

/**
 * 在页面提交问题并等待真实运行完成，返回助手消息。
 *
 * @param page 页面
 * @param prompt 问题
 * @returns 助手消息与运行请求体
 * @author 称霸幼儿园
 */
async function ask(page: Page, prompt: string) {
  const response = page.waitForResponse(
    (item) => item.request().method() === "POST" && item.url().includes("/v1/agent/runs"),
  );
  await page.getByTestId("chat-input").fill(prompt);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const stream = await response;
  expect(stream.status()).toBe(200);
  expect(stream.headers()["content-type"]).toContain("text/event-stream");
  await page.waitForFunction((question) => {
    const sessions = (window as StreamWindow).__anynoteChatStreamStore?.getState().sessions ?? {};
    return Object.values(sessions).some(
      (session) =>
        session.messages.at(-2)?.content === question && Boolean(session.messages.at(-1)?.outcome),
    );
  }, prompt);
  const session = await page.evaluate((question) => {
    const sessions = (window as StreamWindow).__anynoteChatStreamStore?.getState().sessions ?? {};
    return Object.values(sessions).find((item) => item.messages.at(-2)?.content === question);
  }, prompt);
  expect(session?.error).toBeNull();
  const message = session?.messages.at(-1);
  if (!message) throw new Error("运行没有返回助手消息");
  return { message, conversationId: session?.conversationId ?? null };
}

/** 注册桌面或移动端的知识工具正文内联真实栈用例。 */
export function agentContentInlineTests(mobile: boolean) {
  test.describe("M16.8 知识工具正文内联", () => {
    test.skip(process.env.E2E_AGENT_CONTENT_INLINE !== "1", "需显式启用并配置本机脚本化供应商");
    let fixture: Fixture;
    const conversationIds = new Set<number>();
    test.beforeAll(async ({ request }) => {
      const base = await api(request, "POST", "/api/proxy/note/bases", {
        name: `M168-${randomBytes(4).toString("hex")}`,
        detail: "M16.8 正文内联验收",
        type: 0,
        cover: "https://anynote.obs.cn-east-3.myhuaweicloud.com/images/knowledge_base_cover.png",
      });
      fixture = {
        baseId: base.id,
        note369Id: await createNote(request, base.id, NOTE_369_TITLE, NOTE_369_BODY),
        grepNoteId: await createNote(request, base.id, "M168 超长日志样本", grepNoteBody()),
        longNoteId: await createNote(request, base.id, "M168 长文分节规范", longNoteBody()),
      };
    });
    test.afterAll(async ({ request }) => {
      for (const conversationId of conversationIds) {
        await api(request, "DELETE", `/api/proxy/ai/chat/conversations/${conversationId}`);
      }
      if (fixture) await api(request, "DELETE", `/api/proxy/note/bases/${fixture.baseId}`);
    });

    /**
     * 提问并登记会话，供收尾删除。
     *
     * @param page 页面
     * @param prompt 问题
     * @returns 助手消息
     * @author 称霸幼儿园
     */
    const question = async (page: Page, prompt: string) => {
      const { message, conversationId } = await ask(page, prompt);
      if (conversationId !== null) conversationIds.add(conversationId);
      return message;
    };

    /** 复现对话 369：读取带内嵌截图链接的笔记，回答带正文与有效引用，不再误报正文为空。 */
    test("读取带截图链接的笔记时回答带正文与引用，引用可在侧栏打开原笔记", async ({ page }) => {
      await page.goto(
        mobile ? `/m/ai/chat/new?baseId=${fixture.baseId}` : `/ai/chat?baseId=${fixture.baseId}`,
      );
      const message = await question(
        page,
        `M168READ ref=note:${fixture.note369Id} 这篇笔记写了什么`,
      );

      expect(message.outcome).toBe("ANSWERED");
      expect(message.content).toContain("正文开头：# 角色定制");
      expect(message.content).toContain("角色定制包包含菜单、权限点与数据范围三部分");
      expect(message.content).not.toContain("为空");
      expect(message.citations?.length ?? 0).toBeGreaterThan(0);

      const inline = page.locator(".anynote-editor__content a").filter({ hasText: "[1]" });
      await expect(inline).toBeVisible();
      await inline.click();
      const panel = page.getByTestId(mobile ? "side-panel-mobile" : "side-panel");
      await expect(panel).toBeVisible();
      await expect(panel.locator(".anynote-editor__content")).toContainText("角色定制包包含菜单", {
        timeout: 30_000,
      });
    });

    /** 长笔记里的字面匹配：两处命中都被保留，回答给出命中数。 */
    test("在长笔记里查找字面串时两处命中都被保留", async ({ page }) => {
      await page.goto(
        mobile ? `/m/ai/chat/new?baseId=${fixture.baseId}` : `/ai/chat?baseId=${fixture.baseId}`,
      );
      const message = await question(
        page,
        `M168GREP ref=note:${fixture.grepNoteId} pattern=GREP_TARGET_991 找出所有命中`,
      );

      expect(message.outcome).toBe("ANSWERED");
      expect(message.content).toContain("共命中 2 处");
      expect(message.content).toContain("SHORT_HIT_773");
      expect(message.toolCalls).toBe(1);
    });

    /** 读取超过单次上限的小节：按续读点读到结尾并保留原范围，回答包含结尾标识。 */
    test("读取超过单次上限的小节时按续读点读到结尾", async ({ page }) => {
      await page.goto(
        mobile ? `/m/ai/chat/new?baseId=${fixture.baseId}` : `/ai/chat?baseId=${fixture.baseId}`,
      );
      const message = await question(
        page,
        `M168RESUME ref=note:${fixture.longNoteId} heading=第一章_协议细节 请读完这一节`,
      );

      expect(message.outcome).toBe("ANSWERED");
      // 小节约为单次读取上限的 2.5 倍，至少要两次续读才能读到结尾
      const reads = Number(/共读取 (\d+) 次/.exec(message.content ?? "")?.[1] ?? 0);
      expect(reads).toBeGreaterThanOrEqual(3);
      expect(message.content).toContain(RESUME_TAIL);
      expect(message.toolCalls).toBe(reads);
      await expect(page.locator(".anynote-editor__content").last()).toContainText(RESUME_TAIL);
    });
  });
}
