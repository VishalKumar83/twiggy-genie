import { config } from '../config.js';

export interface ToolCall { id: string; type: 'function'; function: { name: string; arguments: string }; extra_content?: unknown }
export type Message =
  | { role: 'system' | 'user'; content: string }
  | { role: 'assistant'; content: string | null; tool_calls?: ToolCall[] }
  | { role: 'tool'; tool_call_id: string; content: string };
export interface ToolSpec { type: 'function'; function: { name: string; description?: string; parameters: unknown } }
export interface Usage { input: number; output: number }

/** The last model that answered, so one slow model does not delay every message. */
let working = '';

async function start(model: string, body: object): Promise<Response> {
  const abort = new AbortController();
  const starting = setTimeout(() => abort.abort(new Error('no answer in time')), config.llm.startTimeoutMs);
  try {
    const res = await fetch(`${config.llm.baseUrl}/chat/completions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${config.llm.apiKey}` },
      body: JSON.stringify({ ...body, model }),
      signal: AbortSignal.any([abort.signal, AbortSignal.timeout(config.llm.startTimeoutMs + 20_000)]),
    });
    if (!res.ok) throw new Error(`${res.status} ${(await res.text()).replace(/\s+/g, ' ').slice(0, 300)}`);
    return res;
  } finally {
    clearTimeout(starting);
  }
}

/** Asks each model in turn until one starts to answer. */
async function request(body: object): Promise<Response> {
  const failures: string[] = [];
  const models = [...config.llm.models].sort((x, y) => Number(y === working) - Number(x === working));
  for (const model of models) {
    try {
      const res = await start(model, body);
      if (failures.length) console.warn(`Using ${model} after: ${failures.join(' | ')}`);
      working = model;
      return res;
    } catch (e) {
      failures.push(`${model}: ${(e as Error).message}`);
    }
  }
  working = '';
  throw new Error(failures.join(' | '));
}

/** One streamed completion from any OpenAI-compatible provider. */
export async function complete(messages: Message[], tools: ToolSpec[], onText: (delta: string) => void) {
  const res = await request({
    messages, tools, stream: true, stream_options: { include_usage: true },
    ...(config.llm.reasoningEffort && { reasoning_effort: config.llm.reasoningEffort }),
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
