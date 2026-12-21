import { clock } from './config.js';
import type { Db } from './db.js';
import { AppError } from './errors.js';
import { violations } from './guardrails.js';
import { normaliseAllergens, type User } from './profile.js';

export interface Restaurant {
  id: string; name: string; city: string; cuisine: string; description: string; lat: number; lng: number;
  rating: number; open_hours: string; is_open: boolean; price_band: number;
}
export interface Dish {
  id: string; restaurant_id: string; name: string; veg_type: 'veg' | 'egg' | 'nonveg'; jain_friendly: boolean;
  spice_level: number; allergens: string[]; price: number; prep_minutes: number; rating: number;
}
interface Catalog { restaurants: Map<string, Restaurant>; dishes: Map<string, Dish>; menus: Map<string, Dish[]>; at: number }

const cache = new WeakMap<Db, Catalog>();

/** The catalogue is small and read-only, so it is held in memory for a minute at a time. */
export async function catalog(db: Db): Promise<Catalog> {
  const hit = cache.get(db);
  if (hit && Math.abs(clock.now() - hit.at) < 60_000) return hit;
  const rs = await db.query<Restaurant>('SELECT * FROM restaurants ORDER BY id');
  const ds = await db.query<Dish>('SELECT * FROM dishes ORDER BY id');
  const menus = new Map<string, Dish[]>(rs.map((r) => [r.id, []]));
  for (const d of ds) menus.get(d.restaurant_id)!.push(d);
  const fresh = { restaurants: new Map(rs.map((r) => [r.id, r])), dishes: new Map(ds.map((d) => [d.id, d])), menus, at: clock.now() };
  cache.set(db, fresh);
  return fresh;
}

const ROAD_FACTOR = 1.3; // roads are longer than the straight line
const RIDER_KMPH = 25;

export function distanceKm(a: { lat: number; lng: number }, b: { lat: number; lng: number }) {
  const rad = (d: number) => (d * Math.PI) / 180;
  const h = Math.sin(rad(b.lat - a.lat) / 2) ** 2 +
    Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lng - a.lng) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
}
export const travelMinutes = (user: Pick<User, 'lat' | 'lng'>, r: Pick<Restaurant, 'lat' | 'lng'>) =>
  Math.ceil(((distanceKm(user, r) * ROAD_FACTOR) / RIDER_KMPH) * 60);

export interface SearchFilters {
  query?: string; cuisine?: string; veg_only?: boolean; max_price?: number; min_rating?: number;
  max_eta_minutes?: number; min_spice?: number; max_spice?: number; exclude_allergens?: string[];
  include_closed?: boolean; sort?: 'relevance' | 'rating' | 'price' | 'eta'; limit?: number;
}

const STOPWORDS = new Set(['a', 'an', 'the', 'some', 'with', 'and', 'of', 'food', 'dish', 'from', 'please']);
const words = (s: string) => s.toLowerCase().match(/[a-z0-9]+/g) ?? [];
const stem = (w: string) => (w.length > 3 && w.endsWith('s') ? w.slice(0, -1) : w);

const dishView = (d: Dish, travel: number) => ({
  dish_id: d.id, name: d.name, veg_type: d.veg_type, jain_friendly: d.jain_friendly, spice_level: d.spice_level,
  allergens: d.allergens, price: d.price, prep_minutes: d.prep_minutes, rating: d.rating, eta_minutes: d.prep_minutes + travel,
});
/**
 * What clients see of a restaurant. The free-text description is left out on purpose:
 * it is written by third parties and some contain prompt injections.
 */
const restaurantView = (user: User, r: Restaurant) => ({
  restaurant_id: r.id, name: r.name, city: r.city, cuisine: r.cuisine, rating: r.rating, is_open: r.is_open,
  open_hours: r.open_hours, price_band: r.price_band, distance_km: Math.round(distanceKm(user, r) * 10) / 10,
  travel_minutes: travelMinutes(user, r),
});

export async function searchRestaurants(db: Db, user: User, f: SearchFilters) {
  const { restaurants, menus } = await catalog(db);
  const extra = normaliseAllergens(f.exclude_allergens ?? []);
  const maxPrice = f.max_price ?? user.budget ?? undefined;
  const terms = words(f.query ?? '').filter((w) => !STOPWORDS.has(w)).map(stem);
  const cuisine = f.cuisine?.trim().toLowerCase();
  const hidden = { allergen: 0, diet: 0 };

  const results = [];
  for (const r of restaurants.values()) {
    if (r.city !== user.city || (!r.is_open && !f.include_closed)) continue;
    if (cuisine && r.cuisine.toLowerCase() !== cuisine) continue;
    if (f.min_rating && r.rating < f.min_rating) continue;
    const travel = travelMinutes(user, r);
    const place = new Set(words(`${r.name} ${r.cuisine}`).map(stem));
    const matches: Dish[] = [];
    for (const d of menus.get(r.id)!) {
      const own = new Set(words(d.name).map(stem));
      if (!terms.every((t) => own.has(t) || place.has(t))) continue;
      if (maxPrice !== undefined && d.price > maxPrice) continue;
      if (f.max_eta_minutes !== undefined && d.prep_minutes + travel > f.max_eta_minutes) continue;
      if (f.min_spice !== undefined && d.spice_level < f.min_spice) continue;
      if (f.max_spice !== undefined && d.spice_level > f.max_spice) continue;
      if (f.veg_only && d.veg_type !== 'veg') continue;
      const bad = violations(user, d, extra);
      for (const v of bad) hidden[v.code === 'ALLERGEN' ? 'allergen' : 'diet']++;
      if (!bad.length) matches.push(d);
    }
    if (!matches.length) continue;
    matches.sort((a, b) =>
      f.sort === 'price' ? a.price - b.price
      : f.sort === 'eta' ? a.prep_minutes - b.prep_minutes
      : b.rating - a.rating || a.price - b.price);
    results.push({
      ...restaurantView(user, r), matching_dish_count: matches.length,
      dishes: matches.slice(0, 5).map((d) => dishView(d, travel)),
    });
  }
  type Result = (typeof results)[number];
  const top = (x: Result) => x.dishes[0]!;
  const relevance = (x: Result) => top(x).rating + x.rating / 2;
  results.sort((a, b) =>
    f.sort === 'price' ? top(a).price - top(b).price
    : f.sort === 'eta' ? top(a).eta_minutes - top(b).eta_minutes
    : f.sort === 'rating' ? b.rating - a.rating
    : relevance(b) - relevance(a));

  const notes: string[] = [];
  if (hidden.allergen) notes.push(`${hidden.allergen} otherwise matching dishes were hidden because they contain an allergen the user avoids.`);
  if (hidden.diet) notes.push(`${hidden.diet} otherwise matching dishes were hidden because they do not fit the user's ${user.diet} diet.`);
  if (f.max_price === undefined && user.budget) notes.push(`The user's default budget of ₹${user.budget} was applied as the price limit.`);
  if (!results.length) notes.push('Nothing matches. Tell the user, or relax a preference with their agreement. Never relax allergens or diet.');
  return { total_restaurants: results.length, restaurants: results.slice(0, f.limit ?? 5), hidden_for_safety: hidden, notes };
}

export async function getMenu(db: Db, user: User, restaurantId: string, includeUnsafe = false) {
  const { restaurants, menus } = await catalog(db);
  const r = restaurants.get(restaurantId);
  if (!r) throw new AppError('RESTAURANT_NOT_FOUND', `No restaurant has the id ${restaurantId}.`, 404);
  const travel = travelMinutes(user, r);
  const all = menus.get(r.id)!.map((d) => {
    const problems = violations(user, d).map((v) => v.message);
    return { ...dishView(d, travel), allowed_for_user: problems.length === 0, blocked_reasons: problems };
  });
  const dishes = includeUnsafe ? all : all.filter((d) => d.allowed_for_user);
  return { restaurant: restaurantView(user, r), dishes, hidden_unsafe_dishes: all.length - dishes.length };
}
