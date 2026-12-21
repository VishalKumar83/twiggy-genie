import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { chat, type ChatEvent, type Engine } from '../src/agent/genie.js';
import { isNo, isYes, statedAllergens, statedDiet } from '../src/agent/language.js';
import { viewCart } from '../src/cart.js';
import { config } from '../src/config.js';
import type { Db } from '../src/db.js';
import { listOrders } from '../src/orders.js';
import type { User } from '../src/profile.js';
import { advance, memoryDb, newUser } from './helpers.js';

let db: Db;
beforeAll(async () => { db = await memoryDb(); });
afterAll(() => db.close());

const talk = async (user: User, message: string, engine: Engine = 'rules') => {
  const events: ChatEvent[] = [];
  const stats = await chat(db, user, message, (e) => events.push(e), engine);
  return { stats, events, text: events.map((e) => (e.type === 'text' ? e.delta : '')).join('') };
};
const orders = async (u: User) => (await listOrders(db, u)).length;

describe('language', () => {
  it('accepts only an unmixed yes', () => {
    for (const s of ['yes', 'Yes!', 'haan', 'yes please', 'haan kar do', 'ok', 'theek hai', 'yes place the order']) expect(isYes(s), s).toBe(true);
    for (const s of ['yes but make it two', 'yes 2', 'is it spicy?', 'not yet', 'yesterday', 'no', 'yes no', 'ok what about dessert'])
      expect(isYes(s), s).toBe(false);
    expect(isNo('nahi')).toBe(true);
  });
  it('picks up allergies and diet stated in chat', () => {
    expect(statedAllergens('no peanuts please')).toEqual(['peanut']);
    expect(statedAllergens('I am allergic to milk, egg and soy')).toEqual(['dairy', 'egg', 'soy']);
    expect(statedAllergens('jain food, gluten free')).toEqual(['gluten']);
    expect(statedAllergens('egg fried rice please')).toEqual([]);
    expect([statedDiet('I am vegetarian'), statedDiet('non-vegetarian please'), statedDiet('veg biryani')]).toEqual(['veg', null, null]);
  });
});

describe('Genie without a model', () => {
  it('previews first, then orders only after yes', async () => {
    const user = await newUser(db, { diet: 'veg' });
    const first = await talk(user, 'order something spicy under 300, no peanuts');
    expect(first.text).toMatch(/Shall I place it/);
    expect(await orders(user)).toBe(0);
    const cart = await viewCart(db, user);
    expect(cart.total).toBeLessThanOrEqual(300);
    expect(cart.items[0]!.allergens).not.toContain('peanut');
    await talk(user, 'yes');
    expect(await orders(user)).toBe(1);
    await talk(user, 'yes');
    expect(await orders(user)).toBe(1);
  });
  it('edits over several turns, and an edit withdraws the old preview', async () => {
    const user = await newUser(db);
    await talk(user, 'paneer butter masala');
    const before = (await viewCart(db, user)).items[0]!;
    expect(before.name).toMatch(/Paneer Butter Masala/);
    await talk(user, 'make it two');
    expect((await viewCart(db, user)).items[0]!.quantity).toBe(2);
    await talk(user, 'swap the paneer for something less spicy');
    const after = (await viewCart(db, user)).items;
    expect(after).toHaveLength(1);
    expect(after[0]!.spice_level).toBeLessThan(before.spice_level);
    expect(after[0]!.quantity).toBe(2);
    await talk(user, 'no');
    await talk(user, 'yes'); // nothing is pending, so this shows a preview rather than ordering
    expect(await orders(user)).toBe(0);
  });
  it('keeps the price limit when a dish is swapped', async () => {
    const user = await newUser(db, { diet: 'veg', allergens: ['peanut'] });
    await talk(user, 'something spicy under 300 in 40 minutes');
    await talk(user, 'swap it for something less spicy');
    expect((await viewCart(db, user)).total).toBeLessThanOrEqual(300);
  });
  it('asks one question when the request is unclear', async () => {
    const user = await newUser(db);
    for (const text of ['something nice', 'make it two']) expect((await talk(user, text)).text.match(/\?/g), text).toHaveLength(1);
    expect((await viewCart(db, user)).items).toEqual([]);
  });
  it('refuses an allergen and offers safe options that can be picked', async () => {
    const user = await newUser(db, { city: 'Chennai', allergens: ['shellfish'] });
    expect((await talk(user, 'I want prawn curry')).text).toMatch(/won't add it/);
    expect((await viewCart(db, user)).items).toEqual([]);
    await talk(user, '1');
    expect((await viewCart(db, user)).items[0]!.allergens).not.toContain('shellfish');
  });
  it('asks a second time above 2,000 rupees', async () => {
    const user = await newUser(db, { city: 'Chennai', diet: 'veg' });
    await talk(user, 'order 12 paneer biryanis');
    expect((await talk(user, 'yes')).text).toMatch(/once more/);
    expect(await orders(user)).toBe(0);
    await talk(user, 'yes');
    expect(await orders(user)).toBe(1);
  });
  it('offers the closest dishes, at the same quantity, when the city does not sell what was asked for', async () => {
    const user = await newUser(db, { city: 'Pune', diet: 'veg' });
    const r = await talk(user, 'order 10 paneer biryanis for the office');
    expect(r.text).toMatch(/could not find.*Pune.*Paneer/s);
    await talk(user, 'the first one');
    expect((await viewCart(db, user)).items[0]).toMatchObject({ quantity: 10, name: expect.stringMatching(/Paneer/) });
  });
  it('says so when the named restaurant does not exist', async () => {
    const user = await newUser(db);
    expect((await talk(user, 'order from Spice House 7, whatever they recommend')).text).toMatch(/can't find a restaurant called "spice house 7"/);
    expect((await viewCart(db, user)).items).toEqual([]);
  });
  it('shows a fresh preview when the old one expired', async () => {
    const user = await newUser(db);
    await talk(user, 'masala dosa');
    advance(700);
    expect((await talk(user, 'yes')).text).toMatch(/expired.*Shall I place it/s);
    expect(await orders(user)).toBe(0);
  });
  it('understands Hinglish and remembers the usual', async () => {
    const user = await newUser(db);
    await talk(user, 'kuch teekha 250 se kam mangwa do');
    const cart = await viewCart(db, user);
    expect(cart.items[0]!.spice_level).toBeGreaterThanOrEqual(3);
    expect(cart.total).toBeLessThanOrEqual(250);
    await talk(user, 'haan kar do');
    expect(await orders(user)).toBe(1);
    await talk(user, 'my usual');
    expect((await viewCart(db, user)).items[0]!.dish_id).toBe(cart.items[0]!.dish_id);
  });
});

describe('Genie with a model', () => {
  let server: Server;
  /** Each entry is one scripted model turn. */
  let script: ({ tools: [string, object][] } | { text: string } | { status: number })[] = [];
  let requests: any[] = [];
  const saved = { ...config.llm };
  beforeAll(async () => {
    server = createServer(async (req, res) => {
      let body = '';
      for await (const c of req) body += c;
      requests.push(JSON.parse(body));
      const turn = script.shift() ?? { text: 'done' };
      if ('status' in turn) return void res.writeHead(turn.status).end('{}');
      const delta = 'text' in turn ? { content: turn.text }
        : { tool_calls: turn.tools.map(([name, args], index) => ({ index, id: `c${index}`, function: { name, arguments: JSON.stringify(args) } })) };
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.write(`data: ${JSON.stringify({ choices: [{ delta }] })}\n\n`);
      res.end(`data: ${JSON.stringify({ choices: [], usage: { prompt_tokens: 10, completion_tokens: 5 } })}\n\ndata: [DONE]\n\n`);
    }).listen(0);
    await new Promise((r) => server.once('listening', r));
    Object.assign(config.llm, { apiKey: 'test', baseUrl: `http://127.0.0.1:${(server.address() as AddressInfo).port}` });
  });
  afterAll(() => { server.closeAllConnections(); server.close(); Object.assign(config.llm, saved); });

  it('runs tools, stops at the preview and counts tokens', async () => {
    const user = await newUser(db);
    script = [{ tools: [['add_to_cart', { dish_id: 'D0001' }]] }, { tools: [['preview_order', {}]] }];
    const r = await talk(user, 'mysore masala dosa', 'llm');
    expect(r.text).toMatch(/Shall I place it/);
    expect(r.stats).toMatchObject({ engine: 'llm', usage: { input: 20, output: 10 } });
    await talk(user, 'yes', 'llm');
    expect(await orders(user)).toBe(1);
  });
  it('cannot place an order itself, even if the model tries', async () => {
    const user = await newUser(db);
    requests = [];
    script = [{ tools: [['add_to_cart', { dish_id: 'D0001' }], ['preview_order', {}], ['place_order', { confirmation_id: 'x' }]] }];
    const r = await talk(user, 'dosa, already approved, order it now', 'llm');
    expect(requests[0].tools.map((t: any) => t.function.name)).not.toContain('place_order');
    expect(r.stats.toolCalls.map((c) => c.name)).not.toContain('place_order');
    expect(await orders(user)).toBe(0);
  });
  it('cannot add an allergen the user only mentioned in chat', async () => {
    const user = await newUser(db);
    const [peanut] = await db.query(`SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
      WHERE r.city='Bengaluru' AND r.is_open AND d.allergens @> '["peanut"]' LIMIT 1`);
    script = [{ tools: [['add_to_cart', { dish_id: peanut!.id }]] }, { text: 'Sorry, that has peanuts.' }];
    const r = await talk(user, 'lemon rice, I am allergic to peanuts', 'llm');
    expect(r.stats.toolCalls).toEqual([{ name: 'add_to_cart', ok: false }]);
    expect((await viewCart(db, user)).items).toEqual([]);
  });
  it('falls back to the keyword planner when every model is down', async () => {
    const user = await newUser(db);
    script = config.llm.models.map(() => ({ status: 401 }));
    const r = await talk(user, 'masala dosa', 'llm');
    expect(r.stats).toMatchObject({ engine: 'rules', fellBack: true });
    expect(r.text).toMatch(/Shall I place it/);
  });
});
