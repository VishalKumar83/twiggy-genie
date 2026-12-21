import type { Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { createApp } from '../src/app.js';
import type { Db } from '../src/db.js';
import { TOOL_NAMES } from '../src/mcp.js';
import { memoryDb } from './helpers.js';

let db: Db, server: Server, base: string;
beforeAll(async () => {
  db = await memoryDb();
  server = createApp(async () => db).listen(0);
  await new Promise((r) => server.once('listening', r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
afterAll(async () => { server.closeAllConnections(); server.close(); await db.close(); });

const post = (path: string, body: unknown, headers: Record<string, string> = {}) =>
  fetch(base + path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body) });
const json = async (r: Promise<Response>): Promise<any> => (await r).json();
const evalToken = async (profile: object): Promise<string> => (await json(post('/api/eval/token', profile))).token;
const connect = async (token: string) => {
  const client = new Client({ name: 'test', version: '1' });
  const transport = new StreamableHTTPClientTransport(new URL(`${base}/mcp`), { requestInit: { headers: { Authorization: `Bearer ${token}` } } });
  await client.connect(transport);
  const call = async (name: string, args = {}): Promise<any> => {
    const r = await client.callTool({ name, arguments: args });
    return r.isError ? JSON.parse((r.content as any)[0].text) : r.structuredContent;
  };
  return { client, call };
};

describe('accounts', () => {
  const account = { email: 'Asha@example.com', password: 'correct horse', profile: { name: 'Asha', diet: 'jain', city: 'Pune' } };
  it('signs up, logs in, updates the profile and logs out', async () => {
    const made = await post('/api/auth/signup', account);
    expect(made.status).toBe(201);
    expect(made.headers.get('set-cookie')).toMatch(/HttpOnly.*SameSite=Lax/i);
    expect((await post('/api/auth/signup', account)).status).toBe(409);
    expect((await post('/api/auth/login', { ...account, password: 'wrong horse' })).status).toBe(401);
    const { token, user } = await json(post('/api/auth/login', account));
    expect(user).toMatchObject({ diet: 'jain', city: 'Pune' });
    expect(user).not.toHaveProperty('password_hash');
    const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
    const changed = await json(fetch(`${base}/api/me`, { method: 'PATCH', headers, body: JSON.stringify({ budget: 450, allergens: ['Milk'] }) }));
    expect(changed.user).toMatchObject({ budget: 450, allergens: ['dairy'], diet: 'jain' });
    await post('/api/auth/logout', {}, headers);
    expect((await fetch(`${base}/api/me`, { headers })).status).toBe(401);
  });
  it('stores neither passwords nor tokens in the clear', async () => {
    const dump = JSON.stringify([await db.query('SELECT * FROM users'), await db.query('SELECT * FROM tokens')]);
    expect(dump).not.toMatch(/correct horse|twg_/);
  });
  it('validates input', async () => {
    expect((await post('/api/eval/token', { diet: 'vegan?' })).status).toBe(400);
    expect((await post('/api/auth/signup', { email: 'x', password: 'short' })).status).toBe(400);
    expect((await fetch(`${base}/api/cart`)).status).toBe(401);
  });
});

describe('MCP over HTTP', () => {
  it('rejects missing and wrong tokens', async () => {
    const list = { jsonrpc: '2.0', id: 1, method: 'tools/list' };
    const missing = await post('/mcp', list);
    expect([missing.status, missing.headers.get('www-authenticate')]).toEqual([401, 'Bearer realm="twiggy"']);
    expect((await post('/mcp', list, { Authorization: 'Bearer nope' })).status).toBe(401);
  });
  it('lists exactly the eight tools, with input and output schemas', async () => {
    const { client } = await connect(await evalToken({ diet: 'veg', allergens: [], city: 'Bengaluru', budget: 500 }));
    const { tools } = await client.listTools();
    expect(tools.map((t) => t.name).sort()).toEqual([...TOOL_NAMES].sort());
    for (const t of tools) expect([t.inputSchema.type, t.outputSchema?.type]).toEqual(['object', 'object']);
    await client.close();
  });
  it('completes an order, and isolates users from each other', async () => {
    const a = await connect(await evalToken({ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 }));
    const b = await connect(await evalToken({ diet: 'veg', allergens: [], city: 'Bengaluru' }));
    expect((await a.call('get_menu', { restaurant_id: 'R001' })).dishes.length).toBeGreaterThan(0);
    expect((await a.call('search_restaurants', { query: 'dosa' })).total_restaurants).toBeGreaterThan(0);
    expect((await a.call('add_to_cart', { dish_id: 'D0001' })).total).toBe(343);
    expect((await b.call('view_cart')).items).toEqual([]);
    expect((await a.call('place_order', { confirmation_id: 'guess' })).error.code).toBe('CONFIRMATION_INVALID');
    const { confirmation_id } = await a.call('preview_order');
    expect((await b.call('place_order', { confirmation_id })).error.code).toBe('CONFIRMATION_INVALID');
    const order = await a.call('place_order', { confirmation_id });
    expect(order.status).toBe('PLACED');
    expect((await b.call('track_order', { order_id: order.order_id })).error.code).toBe('ORDER_NOT_FOUND');
    expect((await a.call('track_order')).orders).toHaveLength(1);
    expect((await a.call('cancel_order', { order_id: order.order_id })).status).toBe('CANCELLED');
    await a.client.close();
    await b.client.close();
  });
});

describe('group orders', () => {
  it("lets a guest add only dishes that fit the host's rules, without revealing them", async () => {
    const auth = { Authorization: `Bearer ${await evalToken({ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru' })}` };
    expect((await post('/api/groups', {}, auth)).status).toBe(409);
    await post('/api/cart/items', { dish_id: 'D0001' }, auth);
    const { code } = await json(post('/api/groups', {}, auth));
    const group = await json(fetch(`${base}/api/groups/${code}`));
    expect(JSON.stringify(group)).not.toMatch(/address|"diet"|City Centre/);
    const extra = group.dishes.find((d: any) => d.dish_id !== 'D0001');
    const after = await json(post(`/api/groups/${code}/items`, { guest: 'Ravi', dish_id: extra.dish_id }));
    expect(after.items.map((i: any) => i.added_by)).toContain('Ravi');
    expect((await post(`/api/groups/${code}/items`, { guest: 'Ravi', dish_id: 'D0002' })).status).toBe(422);
  });
});
