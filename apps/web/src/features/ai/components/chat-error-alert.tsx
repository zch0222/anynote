import { Button } from "@/components/ui/button";
import { AlertCircle, RotateCcw } from "lucide-react";

/**
 * 对话内的运行失败提示。
 *
 * @param message 已确认的错误文案
 * @param onRetry 重新提问；不传时不显示重试按钮
 * @author 称霸幼儿园
 */
export function ChatErrorAlert({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div
      className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger/5 p-3 text-sm text-danger"
      data-testid="chat-error"
    >
      <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span className="flex-1">{message}</span>
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RotateCcw className="size-3.5" aria-hidden="true" />
          重试
        </Button>
      ) : null}
    </div>
  );
}
