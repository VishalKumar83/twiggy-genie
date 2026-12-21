import { signUp } from './auth.js';
import type { Db } from './db.js';
import { AppError } from './errors.js';
import { parse, profileInput } from './profile.js';

/** Public test logins, listed in the README. They hold no real data. */
export const DEMO_PASSWORD = 'twiggy-demo-2026';
const DEMO_USERS = [
  { email: 'veg@demo.twiggy.test', profile: { name: 'Asha', diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500, address: '14 Demo Street, Bengaluru' } },
  { email: 'jain@demo.twiggy.test', profile: { name: 'Jinesh', diet: 'jain', allergens: [], city: 'Mumbai', budget: 600, address: '22 Demo Street, Mumbai' } },
  { email: 'nonveg@demo.twiggy.test', profile: { name: 'Rahul', diet: 'nonveg', allergens: ['shellfish'], city: 'Chennai', address: '8 Demo Street, Chennai' } },
];

export async function ensureDemoUsers(db: Db): Promise<Db> {
  const [row] = await db.query("SELECT count(*)::int AS n FROM users WHERE email LIKE '%@demo.twiggy.test'");
  if (row!.n >= DEMO_USERS.length) return db;
  for (const { email, profile } of DEMO_USERS)
    await signUp(db, email, DEMO_PASSWORD, parse(profileInput, profile)).catch((e) => {
      // Another instance may be creating the same account at the same moment.
      if (!(e instanceof AppError && e.code === 'EMAIL_TAKEN') && e?.code !== '23505') throw e;
    });
  return db;
}
