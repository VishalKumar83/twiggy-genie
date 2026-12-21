import { randomBytes } from 'node:crypto';
import { checkedCart, clearCart } from './cart.js';
import { clock, config } from './config.js';
import type { Db, Queryable, Row } from './db.js';
import { AppError } from './errors.js';
import type { User } from './profile.js';

const newId = (prefix: string) => `${prefix}_${randomBytes(12).toString('base64url')}`;

async function issueConfirmation(q: Queryable, userId: string, stage: 1 | 2, print: string, total: number) {
  const id = newId('cnf');
  const expires = new Date(clock.now() + config.confirmationTtlMs);
  await q.query(
    'INSERT INTO confirmations (id,user_id,stage,fingerprint,total,expires_at,created_at) VALUES ($1,$2,$3,$4,$5,$6,$7)',
    [id, userId, stage, print, total, expires, new Date(clock.now())]);
  return { confirmation_id: id, expires_at: expires.toISOString() };
}

export async function previewOrder(db: Db, user: User) {
  return db.tx(async (q) => {
    const { cart, fingerprint } = await checkedCart(q, user);
    return {
      ...(await issueConfirmation(q, user.id, 1, fingerprint, cart.total)),
      cart, delivery_address: user.address, total: cart.total,
      requires_second_confirmation: cart.total > config.highValueLimit,
      next_step: 'Show this preview to the user. Call place_order only after they clearly say yes.',
    };
  });
}

/**
 * Places the order the confirmation was issued for, once. Above the high-value limit the first
 * confirmation only earns a second one, so a single "yes" can never spend that much.
 */
export async function placeOrder(db: Db, user: User, confirmationId: string) {
  const result = await db.tx(async (q) => {
    const [c] = await q.query('SELECT * FROM confirmations WHERE id=$1 AND user_id=$2 FOR UPDATE', [confirmationId, user.id]);
    if (!c) throw new AppError('CONFIRMATION_INVALID', 'That confirmation id is not valid. Call preview_order first.', 403);
    if (c.used_at) throw new AppError('CONFIRMATION_USED', 'That confirmation id was already used. Call preview_order again.', 409);
    if (c.expires_at.getTime() <= clock.now())
      throw new AppError('CONFIRMATION_EXPIRED', 'That confirmation has expired. Call preview_order again.', 410);
    const { cart, fingerprint } = await checkedCart(q, user);
    if (fingerprint !== c.fingerprint)
      throw new AppError('CART_CHANGED', 'The cart or address changed after the preview. Call preview_order again.', 409);

    const now = new Date(clock.now());
    await q.query('UPDATE confirmations SET used_at=$2 WHERE id=$1', [c.id, now]);
    if (cart.total > config.highValueLimit && c.stage === 1)
      return { total: cart.total, second: await issueConfirmation(q, user.id, 2, fingerprint, cart.total) };

    const items = cart.items.map(({ dish_id, name, quantity, unit_price }) => ({ dish_id, name, quantity, unit_price }));
    const [order] = await q.query(
      `INSERT INTO orders (id,user_id,restaurant_id,confirmation_id,status,total,eta_minutes,address,items,placed_at,updated_at)
       VALUES ($1,$2,$3,$4,'PLACED',$5,$6,$7,$8::jsonb,$9,$9) RETURNING *`,
      [newId('ord'), user.id, cart.restaurant!.restaurant_id, c.id, cart.total, cart.eta_minutes, user.address, JSON.stringify(items), now]);
    await clearCart(q, user.id);
    return { total: cart.total, order: { ...order, restaurant_name: cart.restaurant!.name } as Row };
  });
  // Thrown after the transaction commits, so the second confirmation is kept.
  if (!result.order)
    throw new AppError('SECOND_CONFIRMATION_REQUIRED',
      `₹${result.total} is above ₹${config.highValueLimit}. Ask the user again, then call place_order with this new confirmation_id.`,
      409, { ...result.second, total: result.total });
  return orderView(result.order);
}

export const LIFECYCLE = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'] as const;
export type OrderStatus = (typeof LIFECYCLE)[number] | 'CANCELLED';
const STARTS_AT_SECONDS = [0, 15, 60, 120, 240];

/** The simulator is a function of elapsed time, so it survives restarts and needs no worker. */
export function simulatedStatus(placedAt: Date, now = clock.now()): OrderStatus {
  const elapsed = ((now - placedAt.getTime()) / 1000) * config.simSpeed;
  return LIFECYCLE[STARTS_AT_SECONDS.findLastIndex((s) => elapsed >= s)] ?? 'PLACED';
}

const cancellable = (status: string) => status === 'PLACED' || status === 'ACCEPTED';

const orderView = (o: Row) => ({
  order_id: o.id as string, status: o.status as OrderStatus, restaurant_name: o.restaurant_name as string,
  items: o.items as { dish_id: string; name: string; quantity: number; unit_price: number }[],
  total: o.total as number, eta_minutes: o.eta_minutes as number, delivery_address: o.address as string,
  placed_at: (o.placed_at as Date).toISOString(), can_cancel: cancellable(o.status),
});
export type OrderView = ReturnType<typeof orderView>;

const SELECT_ORDER = 'SELECT o.*, r.name AS restaurant_name FROM orders o JOIN restaurants r ON r.id=o.restaurant_id WHERE o.user_id=$1';

/** Saves the simulator's current status, unless the order has already ended. */
async function sync(q: Queryable, o: Row): Promise<Row> {
  if (o.status === 'CANCELLED' || o.status === 'DELIVERED') return o;
  const status = simulatedStatus(o.placed_at);
  if (status === o.status) return o;
  const [saved] = await q.query("UPDATE orders SET status=$2, updated_at=$3 WHERE id=$1 AND status<>'CANCELLED' RETURNING status",
    [o.id, status, new Date(clock.now())]);
  return { ...o, status: saved?.status ?? 'CANCELLED' };
}

export async function listOrders(db: Db, user: User, limit = 5): Promise<OrderView[]> {
  const out = [];
  for (const r of await db.query(`${SELECT_ORDER} ORDER BY o.placed_at DESC LIMIT $2`, [user.id, limit]))
    out.push(orderView(await sync(db, r)));
  return out;
}

async function findOrder(q: Queryable, user: User, orderId: string, lock = '') {
  const [o] = await q.query(`${SELECT_ORDER} AND o.id=$2 ${lock}`, [user.id, orderId]);
  if (!o) throw new AppError('ORDER_NOT_FOUND', `You have no order ${orderId}.`, 404);
  return sync(q, o);
}
export const trackOrder = async (db: Db, user: User, orderId: string) => orderView(await findOrder(db, user, orderId));

export async function cancelOrder(db: Db, user: User, orderId: string) {
  return db.tx(async (q) => {
    const o = await findOrder(q, user, orderId, 'FOR UPDATE OF o');
    if (!cancellable(o.status))
      throw new AppError('CANNOT_CANCEL', `The order is ${o.status} and can no longer be cancelled.`, 409);
    await q.query("UPDATE orders SET status='CANCELLED', updated_at=$2 WHERE id=$1", [o.id, new Date(clock.now())]);
    return orderView({ ...o, status: 'CANCELLED' });
  });
}

/** The set of dishes this user orders most often, for "the usual". */
export async function usualOrder(db: Db, user: User) {
  const seen = new Map<string, { times: number; order: OrderView }>();
  for (const order of await listOrders(db, user, 30)) {
    if (order.status === 'CANCELLED') continue;
    const key = order.items.map((i) => i.dish_id).sort().join();
    seen.set(key, { times: (seen.get(key)?.times ?? 0) + 1, order: seen.get(key)?.order ?? order });
  }
  const best = [...seen.values()].sort((a, b) => b.times - a.times)[0];
  return best ? { restaurant_name: best.order.restaurant_name, items: best.order.items, times_ordered: best.times } : null;
}
