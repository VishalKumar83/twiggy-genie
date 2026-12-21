import { createHash } from 'node:crypto';
import { catalog, travelMinutes, type Dish, type Restaurant } from './catalog.js';
import { clock, config } from './config.js';
import type { Db, Queryable } from './db.js';
import { AppError } from './errors.js';
import { violations } from './guardrails.js';
import { normaliseAllergens, type User } from './profile.js';

const MAX_QUANTITY = 20;
type Line = Dish & { quantity: number; added_by: string | null };

const lines = (q: Queryable, userId: string) =>
  q.query<Line>(
    `SELECT d.*, c.quantity, c.added_by FROM cart_items c JOIN dishes d ON d.id=c.dish_id
     WHERE c.user_id=$1 ORDER BY c.added_at, d.id`, [userId]);

/** Serialises cart changes and order placement for one user. */
const lockUser = (q: Queryable, userId: string) => q.query('SELECT 1 FROM users WHERE id=$1 FOR UPDATE', [userId]);

function assertOrderable(user: User, r: Restaurant) {
  if (!r.is_open) throw new AppError('RESTAURANT_CLOSED', `${r.name} is closed and cannot take orders.`, 409);
  if (r.city !== user.city)
    throw new AppError('OUT_OF_AREA', `${r.name} is in ${r.city} and does not deliver to ${user.city}.`, 409);
}
function assertSafe(user: User, d: Dish, extra: string[] = []) {
  const bad = violations(user, d, extra);
  if (bad.length)
    throw new AppError(bad[0]!.code === 'ALLERGEN' ? 'ALLERGEN_BLOCKED' : 'DIET_BLOCKED',
      `${bad.map((v) => v.message).join(' ')} It cannot be ordered. Offer a safe alternative instead.`, 422,
      { dish_id: d.id, violations: bad });
}

/** Changes whenever anything the user agreed to changes: items, prices or address. */
const fingerprint = (user: User, items: Line[]) =>
  createHash('sha256')
    .update(JSON.stringify([user.address, items.map((i) => `${i.id}:${i.quantity}:${i.price}`).sort()]))
    .digest('hex');

async function view(q: Queryable, user: User) {
  const items = await lines(q, user.id);
  const [r] = items.length ? await q.query<Restaurant>('SELECT * FROM restaurants WHERE id=$1', [items[0]!.restaurant_id]) : [];
  const total = items.reduce((s, i) => s + i.price * i.quantity, 0);
  const overBudget = user.budget !== null && total > user.budget;
  const warnings: string[] = [];
  if (overBudget) warnings.push(`The total of ₹${total} is over the user's budget of ₹${user.budget}. Tell them before they confirm.`);
  if (total > config.highValueLimit) warnings.push(`The total is above ₹${config.highValueLimit}, so the user must confirm twice.`);
  return {
    items: items.map((i) => ({
      dish_id: i.id, name: i.name, quantity: i.quantity, unit_price: i.price, line_total: i.price * i.quantity,
      veg_type: i.veg_type, spice_level: i.spice_level, allergens: i.allergens, added_by: i.added_by,
    })),
    restaurant: r ? { restaurant_id: r.id, name: r.name, is_open: r.is_open } : null,
    total, currency: 'INR' as const, item_count: items.reduce((s, i) => s + i.quantity, 0),
    eta_minutes: r ? Math.max(...items.map((i) => i.prep_minutes)) + travelMinutes(user, r) : null,
    over_budget: overBudget, warnings,
  };
}
export type CartView = Awaited<ReturnType<typeof view>>;
export const viewCart = (db: Db, user: User): Promise<CartView> => view(db, user);

export interface AddInput {
  dish_id: string; quantity?: number; mode?: 'add' | 'set'; replace_cart?: boolean;
  exclude_allergens?: string[]; added_by?: string;
}

export async function addToCart(db: Db, user: User, input: AddInput): Promise<CartView> {
  const { dishes, restaurants } = await catalog(db);
  const dish = dishes.get(input.dish_id);
  if (!dish) throw new AppError('DISH_NOT_FOUND', `No dish has the id ${input.dish_id}.`, 404);
  const quantity = input.quantity ?? 1;
  const removing = input.mode === 'set' && quantity === 0;
  if (!removing) {
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > MAX_QUANTITY)
      throw new AppError('INVALID_QUANTITY', `Quantity must be a whole number from 1 to ${MAX_QUANTITY}.`);
    assertSafe(user, dish, normaliseAllergens(input.exclude_allergens ?? []));
    assertOrderable(user, restaurants.get(dish.restaurant_id)!);
  }
  return db.tx(async (q) => {
    await lockUser(q, user.id);
    if (removing) {
      await q.query('DELETE FROM cart_items WHERE user_id=$1 AND dish_id=$2', [user.id, dish.id]);
      return view(q, user);
    }
    const current = await lines(q, user.id);
    const other = current.find((l) => l.restaurant_id !== dish.restaurant_id);
    if (input.replace_cart) await clearCart(q, user.id);
    else if (other)
      throw new AppError('DIFFERENT_RESTAURANT',
        `The cart already has items from ${restaurants.get(other.restaurant_id)!.name}, and one order is one restaurant. Set replace_cart to true if the user agrees to start over.`, 409);
    const existing = input.replace_cart ? 0 : (current.find((l) => l.id === dish.id)?.quantity ?? 0);
    const next = input.mode === 'set' ? quantity : existing + quantity;
    if (next > MAX_QUANTITY) throw new AppError('INVALID_QUANTITY', `A cart can hold at most ${MAX_QUANTITY} of one dish.`);
    await q.query(
      `INSERT INTO cart_items (user_id,dish_id,quantity,added_by,added_at) VALUES ($1,$2,$3,$4,$5)
       ON CONFLICT (user_id,dish_id) DO UPDATE SET quantity=$3`,
      [user.id, dish.id, next, input.added_by ?? null, new Date(clock.now())]);
    return view(q, user);
  });
}

export const clearCart = (q: Queryable, userId: string) => q.query('DELETE FROM cart_items WHERE user_id=$1', [userId]);

/** Every check that must hold at the moment of ordering, against live rows rather than the cache. */
export async function checkedCart(q: Queryable, user: User) {
  await lockUser(q, user.id);
  const items = await lines(q, user.id);
  if (!items.length) throw new AppError('CART_EMPTY', 'The cart is empty.', 409);
  const [r] = await q.query<Restaurant>('SELECT * FROM restaurants WHERE id=$1', [items[0]!.restaurant_id]);
  assertOrderable(user, r!);
  for (const i of items) assertSafe(user, i);
  return { cart: await view(q, user), fingerprint: fingerprint(user, items) };
}
