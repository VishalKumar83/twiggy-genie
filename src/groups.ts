import { randomBytes } from 'node:crypto';
import { addToCart, viewCart } from './cart.js';
import { getMenu } from './catalog.js';
import { clock } from './config.js';
import type { Db } from './db.js';
import { AppError } from './errors.js';
import type { User } from './profile.js';

/** A shared link lets friends add dishes from one restaurant to the host's cart. Only the host can order. */
export async function createGroup(db: Db, host: User) {
  const cart = await viewCart(db, host);
  if (!cart.restaurant) throw new AppError('CART_EMPTY', 'Add a dish first, so friends know which restaurant to pick from.', 409);
  const code = randomBytes(9).toString('base64url');
  await db.query('INSERT INTO group_links (code,host_id,restaurant_id,expires_at) VALUES ($1,$2,$3,$4)',
    [code, host.id, cart.restaurant.restaurant_id, new Date(clock.now() + 3 * 3_600_000)]);
  return { code };
}

async function open(db: Db, code: string): Promise<{ host: User; restaurantId: string }> {
  const [row] = await db.query(
    'SELECT g.restaurant_id AS group_restaurant, u.* FROM group_links g JOIN users u ON u.id=g.host_id WHERE g.code=$1 AND g.expires_at>$2',
    [code, new Date(clock.now())]);
  if (!row) throw new AppError('GROUP_NOT_FOUND', 'This group link has expired or does not exist.', 404);
  return { host: row as unknown as User, restaurantId: row.group_restaurant };
}

/** Shows friends the menu and shared cart, but never the host's address, diet or allergens. */
export async function viewGroup(db: Db, code: string) {
  const { host, restaurantId } = await open(db, code);
  const menu = await getMenu(db, host, restaurantId);
  const cart = await viewCart(db, host);
  return {
    host_name: host.name,
    restaurant: { name: menu.restaurant.name, cuisine: menu.restaurant.cuisine },
    dishes: menu.dishes.map(({ dish_id, name, price, veg_type, spice_level, allergens }) =>
      ({ dish_id, name, price, veg_type, spice_level, allergens })),
    items: cart.items.map(({ name, quantity, line_total, added_by }) => ({ name, quantity, line_total, added_by })),
    total: cart.total,
  };
}

export async function addToGroup(db: Db, code: string, guest: string, dishId: string) {
  const { host, restaurantId } = await open(db, code);
  const menu = await getMenu(db, host, restaurantId);
  if (!menu.dishes.some((d) => d.dish_id === dishId))
    throw new AppError('DISH_NOT_AVAILABLE', 'That dish is not available for this group order.', 422);
  await addToCart(db, host, { dish_id: dishId, quantity: 1, added_by: guest });
  return viewGroup(db, code);
}
