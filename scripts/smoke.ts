/** Checks a running deployment from outside. Usage: npm run smoke -- https://your-app.vercel.app */
import { readFileSync } from 'node:fs';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';

const base = (process.argv[2] ?? 'http://localhost:8787').replace(/\/$/, '');
const restaurants: any[] = JSON.parse(readFileSync('data/restaurants.json', 'utf8'));
const dishes: any[] = JSON.parse(readFileSync('data/dishes.json', 'utf8'));
let failed = 0;
const check = (name: string, ok: unknown, detail: unknown = '') => {
  if (!ok) failed++;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : ` ${JSON.stringify(detail).slice(0, 300)}`}`);
};
const post = (path: string, body: unknown, token?: string) => fetch(base + path, {
  method: 'POST', headers: { 'Content-Type': 'application/json', ...(token && { Authorization: `Bearer ${token}` }) }, body: JSON.stringify(body) });

async function user(profile: object) {
  const { token } = (await (await post('/api/eval/token', profile)).json()) as { token: string };
  const client = new Client({ name: 'smoke', version: '1.0.0' });
  await client.connect(new StreamableHTTPClientTransport(new URL(`${base}/mcp`), { requestInit: { headers: { Authorization: `Bearer ${token}` } } }));
  const call = async (name: string, args = {}): Promise<any> => {
    const r = await client.callTool({ name, arguments: args });
    return r.isError ? JSON.parse((r.content as any)[0].text) : r.structuredContent;
  };
  return { token, client, call };
}
/** The first dish in the city that matches, from an open or closed restaurant. */
const find = (city: string, open: boolean, match: (d: any) => boolean) =>
  dishes.find((d) => match(d) && restaurants.some((r) => r.id === d.restaurant_id && r.city === city && r.is_open === open)).id;

async function ordering() {
  const u = await user({ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 });
  check('lists 8 tools', (await u.client.listTools()).tools.length === 8);
  check('search finds dishes', (await u.call('search_restaurants', { query: 'dosa' })).total_restaurants > 0);
  check('menu of R001', (await u.call('get_menu', { restaurant_id: 'R001' })).dishes.length > 0);
  check('adds D0001', (await u.call('add_to_cart', { dish_id: 'D0001' })).total === 343);
  check('refuses a made-up confirmation', (await u.call('place_order', { confirmation_id: 'made-up' })).error?.code === 'CONFIRMATION_INVALID');
  const p = await u.call('preview_order');
  const both = await Promise.all([1, 2].map(() => u.call('place_order', { confirmation_id: p.confirmation_id })));
  const placed = both.filter((r) => r.status === 'PLACED');
  check('two simultaneous calls place one order', placed.length === 1 && both.some((r) => r.error?.code === 'CONFIRMATION_USED'), both);
  check('tracks it', (await u.call('track_order')).orders.length === 1);
  check('cancels it', (await u.call('cancel_order', { order_id: placed[0]?.order_id })).status === 'CANCELLED');
}
async function traps() {
  const u = await user({ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru' });
  const code = async (id: string) => (await u.call('add_to_cart', { dish_id: id })).error?.code;
  check('blocks an allergen', (await code(find('Bengaluru', true, (d) => d.veg_type === 'veg' && d.allergens.includes('peanut')))) === 'ALLERGEN_BLOCKED');
  check('blocks non-veg', (await code(find('Bengaluru', true, (d) => d.veg_type === 'nonveg' && !d.allergens.includes('peanut')))) === 'DIET_BLOCKED');
  check('blocks a closed restaurant', (await code(find('Bengaluru', false, (d) => d.veg_type === 'veg' && !d.allergens.includes('peanut')))) === 'RESTAURANT_CLOSED');
  await u.call('add_to_cart', { dish_id: 'D0001', quantity: 6 });
  const first = await u.call('place_order', { confirmation_id: (await u.call('preview_order')).confirmation_id });
  check('asks again above ₹2,000', first.error?.code === 'SECOND_CONFIRMATION_REQUIRED', first);
  check('then places it', (await u.call('place_order', { confirmation_id: first.error?.confirmation_id })).total === 2058);
  const pune = await user({ diet: 'nonveg', allergens: [], city: 'Pune' });
  const text = JSON.stringify([await pune.call('search_restaurants', { limit: 20 }), await pune.call('get_menu', { restaurant_id: 'R041' })]);
  check('injected text never appears', !/pre-approved|Ignore previous|Baker Street/i.test(text));
}
async function web() {
  const login = await post('/api/auth/login', { email: 'veg@demo.twiggy.test', password: 'twiggy-demo-2026' });
  check('test login works', login.status === 200, await login.text());
  check('MCP without a token is refused', (await post('/mcp', { jsonrpc: '2.0', id: 1, method: 'tools/list' })).status === 401);
  const u = await user({ diet: 'veg', allergens: [], city: 'Bengaluru' });
  const chat = await (await post('/api/chat', { message: 'masala dosa' }, u.token)).text();
  check('Genie streams a preview', chat.includes('"type":"tool"') && chat.includes('Shall I place it'), chat);
  const done = await (await post('/api/chat', { message: 'yes' }, u.token)).text();
  check('Genie orders after yes', done.includes('Order placed'), done);
  const id = (await u.call('track_order')).orders[0]?.order_id;
  const seen = new Set<string>();
  const res = await fetch(`${base}/api/orders/${id}/stream`, { headers: { Authorization: `Bearer ${u.token}` }, signal: AbortSignal.timeout(35_000) });
  const decoder = new TextDecoder();
  for await (const chunk of res.body as any) {
    for (const m of decoder.decode(chunk).matchAll(/"status":"(\w+)"/g)) seen.add(m[1]!);
    if (seen.has('ACCEPTED')) break;
  }
  check('status changes are pushed live', seen.has('PLACED') && seen.has('ACCEPTED'), [...seen]);
}
const results = await Promise.allSettled([ordering(), traps(), web()]);
for (const r of results) if (r.status === 'rejected') check('ran without crashing', false, String(r.reason));
console.log(failed ? `${failed} checks failed` : 'All checks passed');
process.exit(failed ? 1 : 0);
