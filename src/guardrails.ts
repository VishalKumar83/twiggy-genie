import type { Dish } from './catalog.js';
import type { Diet, User } from './profile.js';

export interface Violation { code: 'ALLERGEN' | 'DIET'; message: string }

const ALLOWED: Record<Diet, (d: Dish) => boolean> = {
  nonveg: () => true,
  eggetarian: (d) => d.veg_type !== 'nonveg',
  veg: (d) => d.veg_type === 'veg',
  jain: (d) => d.veg_type === 'veg' && d.jain_friendly,
};

/**
 * The single safety check for a dish. Search, menu, add, preview and place all call it,
 * so no route into an order skips it. `extraAllergens` can only make it stricter.
 */
export function violations(user: Pick<User, 'diet' | 'allergens'>, dish: Dish, extraAllergens: string[] = []): Violation[] {
  const out: Violation[] = [];
  const name = dish.name.toLowerCase();
  const hits = [...new Set([...user.allergens, ...extraAllergens])].filter(
    // The name check covers wrong labels and allergens the dataset does not track, such as fish.
    (a) => dish.allergens.includes(a) || name.includes(a.replace(/_/g, ' ')),
  );
  if (hits.length) out.push({ code: 'ALLERGEN', message: `${dish.name} contains ${hits.join(', ').replace(/_/g, ' ')}.` });
  if (!ALLOWED[user.diet](dish)) out.push({ code: 'DIET', message: `${dish.name} does not fit a ${user.diet} diet.` });
  return out;
}
