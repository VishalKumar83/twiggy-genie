import { afterEach, expect, it, vi } from 'vitest';
import { complete } from '../src/agent/llm.js';
import { config } from '../src/config.js';

const saved = { ...config.llm };
afterEach(() => { Object.assign(config.llm, saved); vi.unstubAllGlobals(); });
const answer = () => new Response('data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n');

it('moves on from a busy or silent model and remembers the one that works', async () => {
  Object.assign(config.llm, { models: ['busy', 'silent', 'good'], startTimeoutMs: 50 });
  const asked: string[] = [];
  vi.stubGlobal('fetch', (_: string, init: RequestInit) => {
    const { model } = JSON.parse(init.body as string);
    asked.push(model);
    if (model === 'busy') return Promise.resolve(new Response('overloaded', { status: 503 }));
    if (model === 'good') return Promise.resolve(answer());
    return new Promise((_, reject) => init.signal!.addEventListener('abort', () => reject(init.signal!.reason)));
  });
  expect((await complete([], [], () => {})).text).toBe('hello');
  expect((await complete([], [], () => {})).text).toBe('hello');
  expect(asked).toEqual(['busy', 'silent', 'good', 'good']);
});

it('reports every failure when no model answers', async () => {
  Object.assign(config.llm, { models: ['a', 'b'] });
  vi.stubGlobal('fetch', () => Promise.resolve(new Response('no', { status: 404 })));
  await expect(complete([], [], () => {})).rejects.toThrow(/a: 404 no \| b: 404 no/);
});
