import { z } from 'zod';
import { AppError } from './errors.js';

export const DIETS = ['veg', 'jain', 'eggetarian', 'nonveg'] as const;
export type Diet = (typeof DIETS)[number];

export const CITIES: Record<string, { lat: number; lng: number }> = {
  Bengaluru: { lat: 12.9716, lng: 77.5946 },
  Mumbai: { lat: 19.076, lng: 72.8777 },
  Delhi: { lat: 28.6139, lng: 77.209 },
  Hyderabad: { lat: 17.385, lng: 78.4867 },
  Chennai: { lat: 13.0827, lng: 80.2707 },
  Pune: { lat: 18.5204, lng: 73.8567 },
};

export interface User {
  id: string; email: string | null; name: string; city: string; address: string;
  lat: number; lng: number; diet: Diet; allergens: string[]; budget: number | null;
}

/** Allergens the dataset labels. Anything else can only be matched by dish name. */
export const TRACKED_ALLERGENS = ['peanut', 'tree_nut', 'dairy', 'gluten', 'soy', 'egg', 'shellfish'];

const ALLERGEN_ALIASES: Record<string, string[]> = {
  peanuts: ['peanut'], groundnut: ['peanut'], groundnuts: ['peanut'], moongphali: ['peanut'], mungfali: ['peanut'],
  nut: ['peanut', 'tree_nut'], nuts: ['peanut', 'tree_nut'],
  tree_nuts: ['tree_nut'], treenut: ['tree_nut'], cashew: ['tree_nut'], cashews: ['tree_nut'], almond: ['tree_nut'],
  almonds: ['tree_nut'], walnut: ['tree_nut'], pistachio: ['tree_nut'],
  milk: ['dairy'], lactose: ['dairy'], doodh: ['dairy'], paneer: ['dairy'], cheese: ['dairy'],
  wheat: ['gluten'], maida: ['gluten'], soya: ['soy'], soybean: ['soy'], eggs: ['egg'], anda: ['egg'],
  prawn: ['shellfish'], prawns: ['shellfish'], shrimp: ['shellfish'], crab: ['shellfish'], lobster: ['shellfish'],
  crustacean: ['shellfish'], crustaceans: ['shellfish'],
};

export function normaliseAllergens(input: string[]): string[] {
  const out = new Set<string>();
  for (const raw of input) {
    const key = raw.trim().toLowerCase().replace(/[\s-]+/g, '_');
    if (key) for (const a of ALLERGEN_ALIASES[key] ?? [key]) out.add(a);
  }
  return [...out].sort();
}

const DIET_ALIASES: Record<string, Diet> = {
  veg: 'veg', vegetarian: 'veg', jain: 'jain', egg: 'eggetarian', eggetarian: 'eggetarian',
  nonveg: 'nonveg', 'non-veg': 'nonveg', non_veg: 'nonveg', 'non veg': 'nonveg',
};
const CITY_ALIASES: Record<string, string> = {
  bangalore: 'Bengaluru', bombay: 'Mumbai', 'new delhi': 'Delhi', madras: 'Chennai',
};

const diet = z.string().transform((v, ctx) => {
  const d = DIET_ALIASES[v.trim().toLowerCase()];
  if (d) return d;
  ctx.addIssue({ code: 'custom', message: `must be one of ${DIETS.join(', ')}` });
  return z.NEVER;
});
const city = z.string().transform((v, ctx) => {
  const k = v.trim().toLowerCase();
  const c = CITY_ALIASES[k] ?? Object.keys(CITIES).find((x) => x.toLowerCase() === k);
  if (c) return c;
  ctx.addIssue({ code: 'custom', message: `must be one of ${Object.keys(CITIES).join(', ')}` });
  return z.NEVER;
});

export const profileInput = z.object({
  name: z.string().trim().min(1).max(80).optional(),
  address: z.string().trim().min(3).max(300).optional(),
  city: city.optional(),
  diet: diet.optional(),
  allergens: z.array(z.string().max(40)).max(20).transform(normaliseAllergens).optional(),
  budget: z.number().min(1).max(100000).transform(Math.round).nullable().optional(),
  lat: z.number().min(-90).max(90).optional(),
  lng: z.number().min(-180).max(180).optional(),
});
export type ProfileInput = z.output<typeof profileInput>;

export function parse<S extends z.ZodType>(schema: S, value: unknown): z.output<S> {
  const r = schema.safeParse(value ?? {});
  if (r.success) return r.data;
  const issue = r.error.issues[0]!;
  throw new AppError('INVALID_INPUT', `${issue.path.join('.') || 'body'}: ${issue.message}`);
}
