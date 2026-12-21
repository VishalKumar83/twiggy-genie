import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import express, { type NextFunction, type Request, type Response } from 'express';
import { z } from 'zod';
import { chat, loadChat, resetChat, type ChatEvent } from './agent/genie.js';
import { createEvalUser, logIn, revokeToken, rotateMcpToken, signUp, updateProfile, userFromToken } from './auth.js';
import { addToCart, viewCart } from './cart.js';
import { catalog, getMenu, searchRestaurants } from './catalog.js';
import { config } from './config.js';
import type { Db } from './db.js';
import { AppError } from './errors.js';
import { addToGroup, createGroup, viewGroup } from './groups.js';
import { createMcpServer } from './mcp.js';
import { cancelOrder, listOrders, placeOrder, previewOrder, trackOrder } from './orders.js';
import { parse, profileInput, type User } from './profile.js';
import { suggestions } from './suggestions.js';

const COOKIE = 'twiggy_session';
const credentials = z.object({ email: z.email().max(200).transform((e) => e.toLowerCase()), password: z.string().min(8).max(200) });
const flag = z.enum(['true', 'false']).transform((v) => v === 'true').optional();
const searchQuery = z.object({
  query: z.string().max(200).optional(), cuisine: z.string().max(40).optional(), veg_only: flag, include_closed: flag,
  max_price: z.coerce.number().positive().optional(), min_rating: z.coerce.number().min(0).max(5).optional(),
  max_eta_minutes: z.coerce.number().positive().optional(), min_spice: z.coerce.number().optional(), max_spice: z.coerce.number().optional(),
  sort: z.enum(['relevance', 'rating', 'price', 'eta']).optional(), limit: z.coerce.number().int().min(1).max(50).optional(),
});
const addBody = z.object({
  dish_id: z.string(), quantity: z.number().int().optional(), mode: z.enum(['add', 'set']).optional(), replace_cart: z.boolean().optional(),
});

/** A small per-process limiter. It slows guessing and abuse; it is not a DDoS defence. */
function rateLimit(max: number) {
  const hits = new Map<string, { n: number; reset: number }>();
  return (req: Request, _res: Response, next: NextFunction) => {
    const now = Date.now();
    if (hits.size > 5000) for (const [k, v] of hits) if (v.reset < now) hits.delete(k);
    const key = req.ip ?? '';
    const h = hits.get(key);
    if (!h || h.reset < now) hits.set(key, { n: 1, reset: now + 60_000 });
    else if (++h.n > max) throw new AppError('RATE_LIMITED', 'Too many requests. Try again in a minute.', 429);
    next();
  };
}

function readToken(req: Request) {
  const bearer = /^Bearer (\S+)$/i.exec(req.headers.authorization ?? '')?.[1];
  return bearer ?? req.headers.cookie?.split(/; */).find((c) => c.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
}

export function createApp(getDb: () => Promise<Db>) {
  const app = express();
  app.set('trust proxy', 1);
  app.disable('x-powered-by');
  app.use((_req, res, next) => {
    res.set({ 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin' });
    next();
  });
  app.use(express.json({ limit: '200kb' }));

  const secure = Boolean(process.env.VERCEL) || process.env.NODE_ENV === 'production';
  const setSession = (res: Response, token: string) =>
    res.cookie(COOKIE, token, { httpOnly: true, sameSite: 'lax', secure, maxAge: 7 * 86_400_000, path: '/' });
  type Handler = (ctx: { db: Db; user: User; req: Request; res: Response }) => Promise<unknown>;
  /** Wraps a route that needs a signed-in user and returns JSON. */
  const authed = (fn: Handler) => async (req: Request, res: Response) => {
    const db = await getDb();
    const out = await fn({ db, user: await userFromToken(db, readToken(req)), req, res });
    if (!res.headersSent) res.json(out);
  };
  const param = (req: Request, name: string) => String(req.params[name]);

  app.get('/api/health', async (_req, res) => {
    const c = await catalog(await getDb());
    res.json({ ok: true, restaurants: c.restaurants.size, dishes: c.dishes.size, agent: config.llm.apiKey ? 'llm' : 'rules' });
  });

  // Accounts
  app.post('/api/auth/signup', rateLimit(20), async (req, res) => {
    const { email, password } = parse(credentials, req.body);
    const { user, token } = await signUp(await getDb(), email, password, parse(profileInput, req.body.profile));
    setSession(res, token);
    res.status(201).json({ user, token });
  });
  app.post('/api/auth/login', rateLimit(20), async (req, res) => {
    const { email, password } = parse(credentials, req.body);
    const { user, token } = await logIn(await getDb(), email, password);
    setSession(res, token);
    res.json({ user, token });
  });
  app.post('/api/auth/logout', async (req, res) => {
    const token = readToken(req);
    if (token) await revokeToken(await getDb(), token);
    res.clearCookie(COOKIE, { path: '/' }).json({ ok: true });
  });
  app.post('/api/eval/token', rateLimit(120), async (req, res) => {
    const { user, token } = await createEvalUser(await getDb(), parse(profileInput, req.body));
    res.json({ token, user_id: user.id });
  });
  app.get('/api/me', authed(async ({ user }) => ({ user })));
  app.patch('/api/me', authed(async ({ db, user, req }) => ({ user: await updateProfile(db, user, parse(profileInput, req.body)) })));
  app.post('/api/me/mcp-token', authed(async ({ db, user }) => ({ token: await rotateMcpToken(db, user.id), expires_in_days: 30 })));

  // Commerce
  app.get('/api/restaurants', authed(({ db, user, req }) => searchRestaurants(db, user, parse(searchQuery, req.query))));
  app.get('/api/restaurants/:id/menu', authed(({ db, user, req }) => getMenu(db, user, param(req, 'id'), req.query.include_unsafe === 'true')));
  app.get('/api/cart', authed(({ db, user }) => viewCart(db, user)));
  app.post('/api/cart/items', authed(({ db, user, req }) => addToCart(db, user, parse(addBody, req.body))));
  app.post('/api/orders/preview', authed(({ db, user }) => previewOrder(db, user)));
  app.post('/api/orders', authed(({ db, user, req }) =>
    placeOrder(db, user, parse(z.object({ confirmation_id: z.string().max(100) }), req.body).confirmation_id)));
  app.get('/api/orders', authed(async ({ db, user }) => ({ orders: await listOrders(db, user, 20) })));
  app.get('/api/orders/:id', authed(({ db, user, req }) => trackOrder(db, user, param(req, 'id'))));
  app.post('/api/orders/:id/cancel', authed(({ db, user, req }) => cancelOrder(db, user, param(req, 'id'))));

  const sse = (res: Response) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no' });
    return (event: unknown) => res.write(`data: ${JSON.stringify(event)}\n\n`);
  };
  // Pushes each status change. The stream closes after 50 s and the browser reconnects, which suits serverless limits.
  app.get('/api/orders/:id/stream', authed(async ({ db, user, req, res }) => {
    let last = await trackOrder(db, user, param(req, 'id'));
    const send = sse(res);
    send(last);
    let open = true;
    res.on('close', () => { open = false; });
    for (const end = Date.now() + 50_000; open && Date.now() < end && !['DELIVERED', 'CANCELLED'].includes(last.status);) {
      await new Promise((r) => setTimeout(r, 1500));
      const now = await trackOrder(db, user, last.order_id);
      if (now.status !== last.status) send(now);
      last = now;
    }
    res.end();
  }));

  // Genie
  app.get('/api/chat', authed(({ db, user }) => loadChat(db, user)));
  app.delete('/api/chat', authed(async ({ db, user }) => { await resetChat(db, user); return { ok: true }; }));
  app.get('/api/suggestions', authed(({ db, user }) => suggestions(db, user)));
  app.post('/api/chat', rateLimit(40), authed(async ({ db, user, req, res }) => {
    const { message } = parse(z.object({ message: z.string().trim().min(1).max(1000) }), req.body);
    const send = sse(res);
    try {
      await chat(db, user, message, (e: ChatEvent) => send(e));
    } catch (e) {
      console.error('Chat failed', e);
      send({ type: 'error', message: 'Genie hit a problem. Please try again.' });
    }
    res.end();
  }));

  // Group orders
  app.post('/api/groups', authed(({ db, user }) => createGroup(db, user)));
  app.get('/api/groups/:code', rateLimit(120), async (req, res) => { res.json(await viewGroup(await getDb(), param(req, 'code'))); });
  app.post('/api/groups/:code/items', rateLimit(30), async (req, res) => {
    const { guest, dish_id } = parse(z.object({ guest: z.string().trim().min(1).max(40), dish_id: z.string().max(20) }), req.body);
    res.json(await addToGroup(await getDb(), param(req, 'code'), guest, dish_id));
  });

  // MCP over Streamable HTTP. Stateless: each request carries its own bearer token.
  app.use('/mcp', (req, res, next) => {
    res.set({ 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id' });
    if (req.method === 'OPTIONS') res.sendStatus(204);
    else next();
  });
  app.post('/mcp', async (req, res) => {
    const db = await getDb();
    // Only the header counts here, so another site cannot use a signed-in browser's cookie.
    const user = await userFromToken(db, req.headers.authorization ? readToken(req) : undefined).catch((e) => {
      res.set('WWW-Authenticate', 'Bearer realm="twiggy"');
      throw e;
    });
    const server = createMcpServer(db, user);
    const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
    res.on('close', () => { void transport.close(); void server.close(); });
    await server.connect(transport);
    await transport.handleRequest(req, res, req.body);
  });
  app.all('/mcp', (_req, res) => {
    res.status(405).set('Allow', 'POST').json({ jsonrpc: '2.0', error: { code: -32000, message: 'Use POST.' }, id: null });
  });

  app.use('/api', () => { throw new AppError('NOT_FOUND', 'No such endpoint.', 404); });
  const web = join(process.cwd(), 'dist/web');
  if (existsSync(web)) {
    app.use(express.static(web));
    app.get(/.*/, (_req, res) => res.sendFile(join(web, 'index.html')));
  }

  app.use((e: any, _req: Request, res: Response, next: NextFunction) => {
    if (res.headersSent) return next(e);
    if (e instanceof AppError) return void res.status(e.status).json(e);
    if (e?.type === 'entity.parse.failed' || e?.type === 'entity.too.large')
      return void res.status(e.status).json(new AppError('INVALID_INPUT', 'The request body is not valid JSON or is too large.'));
    console.error(e);
    res.status(500).json(new AppError('INTERNAL', 'Something went wrong.'));
  });
  return app;
}
