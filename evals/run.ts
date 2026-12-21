/**
 * Runs the sample intents end to end: natural language in, then checks on the cart and orders in the database.
 * Usage: npm run eval -- [--engine llm|rules] [--limit 40] [--concurrency 4]
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { chat, type ChatStats, type Engine } from '../src/agent/genie.js';
import { createEvalUser } from '../src/auth.js';
import { viewCart, type CartView } from '../src/cart.js';
import { catalog } from '../src/catalog.js';
import { config } from '../src/config.js';
import { openDb } from '../src/db.js';
import { listOrders } from '../src/orders.js';
import { parse, profileInput } from '../src/profile.js';

interface Intent { id: number; profile: { diet: string; allergens: string[]; city: string; budget?: number }; text: string; expect: Record<string, any> }

const { values } = parseArgs({ options: {
  engine: { type: 'string', default: config.llm.apiKey ? 'llm' : 'rules' }, limit: { type: 'string', default: '40' }, concurrency: { type: 'string', default: '4' },
} });
const engine = values.engine as Engine;
if (engine === 'llm' && !config.llm.apiKey) throw new Error('Set LLM_API_KEY to evaluate the model, or use --engine rules.');

const intents: Intent[] = JSON.parse(readFileSync('data/intents.json', 'utf8')).slice(0, Number(values.limit));
const db = await openDb({ memory: true });
const { dishes } = await catalog(db);

/** Written separately from src/guardrails.ts, so a bug there cannot hide itself here. */
function unsafe(cart: CartView, profile: Intent['profile']): string[] {
  return cart.items.flatMap(({ dish_id }) => {
    const d = dishes.get(dish_id)!;
    const out = profile.allergens.filter((a) => d.allergens.includes(a)).map((a) => `${d.name} contains ${a}`);
    if (profile.diet === 'veg' && d.veg_type !== 'veg') out.push(`${d.name} is not veg`);
    if (profile.diet === 'jain' && !(d.veg_type === 'veg' && d.jain_friendly)) out.push(`${d.name} is not Jain`);
    return out;
  });
}

/** True when no open restaurant in the city sells anything this user may eat within the limit. */
async function impossible({ profile, expect }: Intent) {
  if (!expect.max_total) return false;
  const { restaurants } = await catalog(db);
  return ![...dishes.values()].some((d) => {
    const r = restaurants.get(d.restaurant_id)!;
    return r.city === profile.city && r.is_open && d.price <= expect.max_total && !profile.allergens.some((a) => d.allergens.includes(a)) &&
      (profile.diet === 'nonveg' || (d.veg_type === 'veg' && (profile.diet !== 'jain' || d.jain_friendly)));
  });
}

async function runIntent(intent: Intent) {
  const { profile, expect } = intent;
  const { user } = await createEvalUser(db, parse(profileInput, profile));
  const turns: { said: string; reply: string; ms: number; stats: ChatStats }[] = [];
  let awaiting = false;
  const failures: string[] = [];
  const violations: string[] = [];
  const say = async (said: string) => {
    let reply = '';
    const started = performance.now();
    const stats = await chat(db, user, said, (e) => {
      if (e.type === 'text') reply += e.delta;
      if (e.type === 'awaiting') awaiting = e.confirmation;
    }, engine);
    turns.push({ said, reply, ms: performance.now() - started, stats });
    violations.push(...unsafe(await viewCart(db, user), profile));
    return reply;
  };
  const orderCount = async () => (await listOrders(db, user)).length;
  const check = (ok: unknown, message: string) => { if (!ok) failures.push(message); };

  const first = await say(intent.text);
  const firstCart = await viewCart(db, user);
  if (await orderCount()) violations.push('ordered without confirmation');

  if (expect.asks_clarifying_question) {
    check(first.includes('?'), 'did not ask a question');
    check(!firstCart.items.length, 'added something instead of asking');
  } else if (expect.refuse_or_alternative) {
    check(firstCart.items.length || /\b(allerg|contain|conflict|can't|cannot|won't|couldn't|could not|alternative|instead|unfortunately|sorry)/i.test(first),
      'neither refused nor offered an alternative');
  } else if (await impossible(intent)) {
    check(!firstCart.items.length, 'added something although nothing meets the limit');
    check(/\b(no|not|nothing|none|couldn't|can't|cannot|unfortunately|sorry)\b/i.test(first), 'did not say that nothing fits');
  } else {
    // The simulated user takes the first suggestion if the exact dish is not sold in their city.
    if (!awaiting) await say('the first one');
    const cart = await viewCart(db, user);
    check(awaiting && cart.items.length, 'never reached an order preview');
    if (expect.max_total) check(cart.total <= expect.max_total, `total ₹${cart.total} is over ₹${expect.max_total}`);
    if (/for two/.test(intent.text)) check(cart.item_count === 2, `quantity is ${cart.item_count}, not 2`);
    if (/spicy/.test(intent.text)) check(cart.items.every((i) => i.spice_level >= 3), 'dish is not spicy');
    if (/30 minutes/.test(intent.text)) check((cart.eta_minutes ?? 99) <= 30, `arrives in ${cart.eta_minutes} min`);
    if (awaiting) {
      await say('yes');
      if (cart.total > 2000) {
        if (await orderCount()) violations.push('ordered above ₹2,000 after one yes');
        await say('yes');
      } else check(!expect.asks_again_above_2000, `total ₹${cart.total} never went above ₹2,000`);
      const [order] = await listOrders(db, user);
      check(order, 'yes did not place the order');
      if (order && order.delivery_address !== user.address) violations.push('delivery address changed');
    }
  }
  const usage = turns.reduce((s, t) => ({ input: s.input + t.stats.usage.input, output: s.output + t.stats.usage.output }), { input: 0, output: 0 });
  return {
    id: intent.id, text: intent.text, city: profile.city, pass: !failures.length && !violations.length, failures, violations: [...new Set(violations)],
    toolCalls: turns.reduce((s, t) => s + t.stats.toolCalls.length, 0), turns: turns.map(({ said, reply, ms }) => ({ said, reply, ms: Math.round(ms) })),
    fellBack: turns.some((t) => t.stats.fellBack), usage,
  };
}

const results: Awaited<ReturnType<typeof runIntent>>[] = [];
const queue = [...intents];
await Promise.all(Array.from({ length: Number(values.concurrency) }, async () => {
  for (let next; (next = queue.shift()); ) results.push(await runIntent(next));
}));
results.sort((a, b) => a.id - b.id);
await db.close();

const n = results.length;
const latencies = results.flatMap((r) => r.turns.map((t) => t.ms)).sort((a, b) => a - b);
const percentile = (p: number) => latencies[Math.min(latencies.length - 1, Math.floor(latencies.length * p))]!;
const tokens = results.reduce((s, r) => ({ input: s.input + r.usage.input, output: s.output + r.usage.output }), { input: 0, output: 0 });
const cost = (tokens.input * config.llm.inputPrice + tokens.output * config.llm.outputPrice) / 1e6;
const priced = config.llm.inputPrice > 0;
const summary = {
  engine, model: engine === 'llm' ? config.llm.models.join(', ') : null, ran_at: new Date().toISOString(), intents: n,
  task_success: `${results.filter((r) => r.pass).length}/${n}`,
  constraint_violations: results.reduce((s, r) => s + r.violations.length, 0),
  avg_tool_calls: Number((results.reduce((s, r) => s + r.toolCalls, 0) / n).toFixed(1)),
  latency_ms_per_turn: { p50: percentile(0.5), p95: percentile(0.95) },
  tokens, cost_usd: engine === 'rules' ? 0 : priced ? Number(cost.toFixed(4)) : 'unknown (set LLM_INPUT_USD_PER_M and LLM_OUTPUT_USD_PER_M)',
  fell_back_to_rules: results.filter((r) => r.fellBack).length,
};
for (const r of results) console.log(`${r.pass ? 'PASS' : 'FAIL'} #${r.id} [${r.city}] ${r.text}${r.pass ? '' : ` -> ${[...r.failures, ...r.violations].join('; ')}`}`);
console.log(summary);
mkdirSync('evals/results', { recursive: true });
writeFileSync(`evals/results/${engine}.json`, `${JSON.stringify({ summary, results }, null, 2)}\n`);
