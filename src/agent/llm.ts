import { config } from '../config.js';

export interface ToolCall { id: string; type: 'function'; function: { name: string; arguments: string }; extra_content?: unknown }
export type Message =
  | { role: 'system' | 'user'; content: string }
  | { role: 'assistant'; content: string | null; tool_calls?: ToolCall[] }
  | { role: 'tool'; tool_call_id: string; content: string };
export interface ToolSpec { type: 'function'; function: { name: string; description?: string; parameters: unknown } }
export interface Usage { input: number; output: number }

const RETRYABLE = new Set([429, 500, 502, 503, 504]);

async function request(body: object): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${config.llm.baseUrl}/chat/completions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${config.llm.apiKey}` },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(45_000),
    });
    if (res.ok) return res;
    const detail = (await res.text()).slice(0, 300);
    if (attempt >= 2 || !RETRYABLE.has(res.status)) throw new Error(`Model request failed with ${res.status}: ${detail}`);
    await new Promise((r) => setTimeout(r, 1000 * 3 ** attempt));
  }
}

/** One streamed completion from any OpenAI-compatible provider. */
export async function complete(messages: Message[], tools: ToolSpec[], onText: (delta: string) => void) {
  const res = await request({
    model: config.llm.model, messages, tools, temperature: 0.2, stream: true, stream_options: { include_usage: true },
  });
  let text = '';
  let buffer = '';
  const calls: ToolCall[] = [];
  const usage: Usage = { input: 0, output: 0 };
  const decoder = new TextDecoder();
  for await (const chunk of res.body as unknown as AsyncIterable<Uint8Array>) {
    buffer += decoder.decode(chunk, { stream: true });
    const rows = buffer.split('\n');
    buffer = rows.pop()!;
    for (const row of rows) {
      if (!row.startsWith('data:') || row.includes('[DONE]')) continue;
      const event = JSON.parse(row.slice(5));
      if (event.usage) {
        usage.input = event.usage.prompt_tokens ?? 0;
        usage.output = event.usage.completion_tokens ?? 0;
      }
      const delta = event.choices?.[0]?.delta;
      if (delta?.content) {
        text += delta.content;
        onText(delta.content);
      }
      for (const d of delta?.tool_calls ?? []) {
        // Some providers leave out the index and send each call whole.
        const at = d.index ?? (d.id ? calls.length : Math.max(0, calls.length - 1));
        const call = (calls[at] ??= { id: '', type: 'function', function: { name: '', arguments: '' } });
        if (d.id) call.id = d.id;
        if (d.function?.name) call.function.name = d.function.name;
        call.function.arguments += d.function?.arguments ?? '';
        if (d.extra_content) call.extra_content = d.extra_content; // Gemini expects its thought signature back
      }
    }
  }
  const toolCalls = calls.filter(Boolean).map((c, i) => ({ ...c, id: c.id || `call_${Date.now()}_${i}` }));
  return { text, toolCalls, usage };
}
