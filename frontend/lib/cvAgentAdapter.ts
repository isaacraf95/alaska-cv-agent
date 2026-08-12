import type { ChatModelAdapter } from "@assistant-ui/react";

const BACKEND_URL = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

function getVisitorId(): string {
  const key = "cv_agent_visitor_id";
  let id = localStorage.getItem(key);
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem(key, id);
  }
  return id;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type ToolCallPart = {
  type: "tool-call";
  toolCallId: string;
  toolName: string;
  args: Record<string, any>;
  argsText: string;
  result?: unknown;
};
type TextPart = { type: "text"; text: string };

export const cvAgentAdapter: ChatModelAdapter = {
  async *run({ messages, abortSignal }) {
    const lastUserMessage = [...messages].reverse().find((m) => m.role === "user");
    const text = lastUserMessage?.content
      .filter((p): p is { type: "text"; text: string } => p.type === "text")
      .map((p) => p.text)
      .join("") ?? "";

    const response = await fetch(`${BACKEND_URL}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ visitor_id: getVisitorId(), message: text }),
      signal: abortSignal,
    });

    if (!response.ok || !response.body) {
      throw new Error(`HTTP ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    // full accumulated state, resent every yield — avoids relying on the
    // runtime's delta-merge semantics for interleaved text/tool-call parts
    const parts: (TextPart | ToolCallPart)[] = [];
    const toolCallIndex = new Map<string, number>();

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        const line = frame.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const event = JSON.parse(line.slice("data: ".length));

        if (event.type === "text") {
          // consecutive deltas grow the same paragraph; a delta right after a
          // tool-call starts a new one, so only merge into an already-text tail
          const last = parts[parts.length - 1];
          if (last?.type === "text") {
            last.text += event.content;
          } else {
            parts.push({ type: "text", text: event.content });
          }
        } else if (event.type === "function_call") {
          toolCallIndex.set(event.id, parts.length);
          parts.push({
            type: "tool-call",
            toolCallId: event.id,
            toolName: event.name,
            args: event.args,
            argsText: JSON.stringify(event.args),
          });
        } else if (event.type === "function_response") {
          const idx = toolCallIndex.get(event.id);
          if (idx !== undefined) {
            const existing = parts[idx] as ToolCallPart;
            parts[idx] = { ...existing, result: event.result };
          }
        } else if (event.type === "error") {
          throw new Error(event.message);
        } else {
          continue;
        }

        yield { content: [...parts] };
      }
    }
  },
};
