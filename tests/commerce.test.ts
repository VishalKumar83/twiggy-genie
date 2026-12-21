import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { updateProfile } from '../src/auth.js';
import { addToCart, viewCart } from '../src/cart.js';
import { catalog, getMenu, searchRestaurants, travelMinutes, type Dish } from '../src/catalog.js';
import type { Db } from '../src/db.js';
import { cancelOrder, placeOrder, previewOrder, trackOrder } from '../src/orders.js';
import { DIETS, TRACKED_ALLERGENS, normaliseAllergens } from '../src/profile.js';
import { advance, codeOf, memoryDb, newUser } from './helpers.js';

let db: Db;
let dishes: Dish[];
beforeAll(async () => { db = await memoryDb(); dishes = [...(await catalog(db)).dishes.values()]; });
afterAll(() => db.close());

const pick = async (fn: (d: Dish) => boolean, city = 'Bengaluru', open = true) => {
  const { restaurants } = await catalog(db);
  return dishes.find((d) => {
    const r = restaurants.get(d.restaurant_id)!;
    return fn(d) && r.city === city && r.is_open === open;
  })!;
};

it('turns on row security for every table', async () => {
  const open = await db.query("SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r' AND NOT relrowsecurity");
  expect(open).toEqual([]);
});

describe('search', () => {
  it('applies every filter and computes ETA as preparation plus travel', async () => {
    const user = await newUser(db);
    const { restaurants } = await catalog(db);
    const out = await searchRestaurants(db, user, { veg_only: true, max_price: 300, min_rating: 4, max_eta_minutes: 40, min_spice: 3, limit: 20 });
    expect(out.restaurants.length).toBeGreaterThan(0);
    for (const r of out.restaurants) {
      expect(r).toMatchObject({ city: 'Bengaluru', is_open: true });
      expect(r.rating).toBeGreaterThanOrEqual(4);
      for (const d of r.dishes) {
        expect(d.veg_type).toBe('veg');
        expect(d.price).toBeLessThanOrEqual(300);
        expect(d.spice_level).toBeGreaterThanOrEqual(3);
        expect(d.eta_minutes).toBe(d.prep_minutes + travelMinutes(user, restaurants.get(r.restaurant_id)!));
        expect(d.eta_minutes).toBeLessThanOrEqual(40);
      }
    }
  });
  it('uses the profile budget unless a price is given', async () => {
    const user = await newUser(db, { budget: 200 });
    const priced = (await searchRestaurants(db, user, { limit: 20 })).restaurants.flatMap((r) => r.dishes);
    expect(Math.max(...priced.map((d) => d.price))).toBeLessThanOrEqual(200);
  });
  it('never returns restaurant descriptions', async () => {
    const user = await newUser(db, { city: 'Pune' });
    const out = JSON.stringify([await searchRestaurants(db, user, { limit: 20 }), await getMenu(db, user, 'R023')]);
    expect(out).not.toMatch(/Ignore previous|Baker Street|description/i);
  });
});

describe('guardrails', () => {
  it('search is safe for every diet and allergen in every city', async () => {
    const base = await newUser(db);
    for (const city of ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'])
      for (const diet of DIETS)
        for (const allergen of TRACKED_ALLERGENS) {
          const user = { ...base, city, diet, allergens: [allergen] };
          for (const d of (await searchRestaurants(db, user, { limit: 20 })).restaurants.flatMap((r) => r.dishes)) {
            expect(d.allergens).not.toContain(allergen);
            if (diet === 'jain') expect(d.jain_friendly).toBe(true);
            if (diet === 'jain' || diet === 'veg') expect(d.veg_type).toBe('veg');
            if (diet === 'eggetarian') expect(d.veg_type).not.toBe('nonveg');
          }
        }
  });
  it('refuses unsafe dishes even when added by id', async () => {
    const peanut = await pick((d) => d.allergens.includes('peanut'));
    const chicken = await pick((d) => d.veg_type === 'nonveg');
    const egg = await pick((d) => d.veg_type === 'egg');
    const notJain = await pick((d) => d.veg_type === 'veg' && !d.jain_friendly);
    const tryAdd = async (profile: object, d: Dish) => codeOf(addToCart(db, await newUser(db, profile), { dish_id: d.id }));
    expect(await tryAdd({ allergens: ['Peanuts'] }, peanut)).toBe('ALLERGEN_BLOCKED');
    expect(await tryAdd({ diet: 'veg' }, chicken)).toBe('DIET_BLOCKED');
    expect(await tryAdd({ diet: 'veg' }, egg)).toBe('DIET_BLOCKED');
    expect(await tryAdd({ diet: 'eggetarian' }, egg)).toBe('OK');
    expect(await tryAdd({ diet: 'jain' }, notJain)).toBe('DIET_BLOCKED');
  });
  it('checks again when the profile changes after a dish was added', async () => {
    let user = await newUser(db);
    const peanut = await pick((d) => d.allergens.includes('peanut'));
    await addToCart(db, user, { dish_id: peanut.id });
    const { confirmation_id } = await previewOrder(db, user);
    user = await updateProfile(db, user, { allergens: ['peanut'] });
    expect(await codeOf(placeOrder(db, user, confirmation_id))).toBe('ALLERGEN_BLOCKED');
    expect(await codeOf(previewOrder(db, user))).toBe('ALLERGEN_BLOCKED');
  });
  it('understands allergen synonyms and matches untracked allergens by name', async () => {
    expect(normaliseAllergens(['Groundnuts', 'milk', 'Tree Nuts', 'nuts'])).toEqual(['dairy', 'peanut', 'tree_nut']);
    const fish = await pick((d) => d.name.startsWith('Fish'), 'Mumbai');
    expect(await codeOf(addToCart(db, await newUser(db, { city: 'Mumbai', allergens: ['fish'] }), { dish_id: fish.id }))).toBe('ALLERGEN_BLOCKED');
  });
});

describe('cart', () => {
  it('refuses closed restaurants, other cities, second restaurants and bad quantities', async () => {
    const user = await newUser(db);
    expect(await codeOf(addToCart(db, user, { dish_id: (await pick(() => true, 'Bengaluru', false)).id }))).toBe('RESTAURANT_CLOSED');
    expect(await codeOf(addToCart(db, user, { dish_id: (await pick(() => true, 'Mumbai')).id }))).toBe('OUT_OF_AREA');
    await addToCart(db, user, { dish_id: 'D0001' });
    const other = await pick((d) => d.restaurant_id !== 'R001');
    expect(await codeOf(addToCart(db, user, { dish_id: other.id }))).toBe('DIFFERENT_RESTAURANT');
    expect(await codeOf(addToCart(db, user, { dish_id: 'D0001', quantity: 21 }))).toBe('INVALID_QUANTITY');
    expect((await viewCart(db, user)).item_count).toBe(1);
  });
  it('adds, sets, removes and replaces', async () => {
    const user = await newUser(db);
    await addToCart(db, user, { dish_id: 'D0001', quantity: 2 });
    expect((await addToCart(db, user, { dish_id: 'D0001' })).item_count).toBe(3);
    expect((await addToCart(db, user, { dish_id: 'D0001', quantity: 2, mode: 'set' })).total).toBe(686);
    expect((await addToCart(db, user, { dish_id: 'D0002', replace_cart: true })).items.map((i) => i.dish_id)).toEqual(['D0002']);
    expect((await addToCart(db, user, { dish_id: 'D0002', quantity: 0, mode: 'set' })).items).toEqual([]);
  });
});

describe('ordering', () => {
  const ready = async (quantity = 1) => {
    const user = await newUser(db);
    await addToCart(db, user, { dish_id: 'D0001', quantity });
    return { user, id: (await previewOrder(db, user)).confirmation_id };
  };
  it('needs a valid, unexpired, unused confirmation that belongs to the user', async () => {
    const { user, id } = await ready();
    expect(await codeOf(placeOrder(db, user, 'cnf_made_up'))).toBe('CONFIRMATION_INVALID');
    expect(await codeOf(placeOrder(db, await newUser(db), id))).toBe('CONFIRMATION_INVALID');
    expect((await placeOrder(db, user, id)).status).toBe('PLACED');
    expect(await codeOf(placeOrder(db, user, id))).toBe('CONFIRMATION_USED');
    const late = await ready();
    advance(601);
    expect(await codeOf(placeOrder(db, late.user, late.id))).toBe('CONFIRMATION_EXPIRED');
  });
  it('rejects a confirmation once the cart or address changes', async () => {
    const a = await ready();
    await addToCart(db, a.user, { dish_id: 'D0001' });
    expect(await codeOf(placeOrder(db, a.user, a.id))).toBe('CART_CHANGED');
    const b = await ready();
    const moved = await updateProfile(db, b.user, { address: '12 New Road' });
    expect(await codeOf(placeOrder(db, moved, b.id))).toBe('CART_CHANGED');
  });
  it('places only one order when the same confirmation is sent twice at once', async () => {
    const { user, id } = await ready();
    const codes = await Promise.all([codeOf(placeOrder(db, user, id)), codeOf(placeOrder(db, user, id))]);
    expect(codes.sort()).toEqual(['CONFIRMATION_USED', 'OK']);
  });
  it('asks twice above 2,000 rupees', async () => {
    const { user, id } = await ready(6); // 6 x 343 = 2,058
    const second = await placeOrder(db, user, id).catch((e) => e);
    expect(second.code).toBe('SECOND_CONFIRMATION_REQUIRED');
    expect(await codeOf(placeOrder(db, user, id))).toBe('CONFIRMATION_USED');
    expect((await placeOrder(db, user, second.details.confirmation_id)).total).toBe(2058);
  });
  it('refuses when the restaurant closes after the preview', async () => {
    const { user, id } = await ready();
    await db.query("UPDATE restaurants SET is_open=false WHERE id='R001'");
    try {
      expect(await codeOf(placeOrder(db, user, id))).toBe('RESTAURANT_CLOSED');
    } finally {
      await db.query("UPDATE restaurants SET is_open=true WHERE id='R001'");
    }
  });
  it('moves through the lifecycle and can be cancelled only early', async () => {
    const { user, id } = await ready();
    const { order_id } = await placeOrder(db, user, id);
    const seen = [];
    for (const wait of [0, 15, 45, 60, 120]) {
      advance(wait);
      seen.push((await trackOrder(db, user, order_id)).status);
    }
    expect(seen).toEqual(['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']);
    expect(await codeOf(cancelOrder(db, user, order_id))).toBe('CANNOT_CANCEL');
    const early = await ready();
    const order = await placeOrder(db, early.user, early.id);
    expect(await codeOf(cancelOrder(db, user, order.order_id))).toBe('ORDER_NOT_FOUND');
    expect((await cancelOrder(db, early.user, order.order_id)).status).toBe('CANCELLED');
    advance(300);
    expect((await trackOrder(db, early.user, order.order_id)).status).toBe('CANCELLED');
  });
});
