import { createEvalUser } from '../src/auth.js';
import { clock } from '../src/config.js';
import { openDb, type Db } from '../src/db.js';
import type { AppError } from '../src/errors.js';
import { parse, profileInput } from '../src/profile.js';

export const memoryDb = () => openDb({ memory: true });
export const newUser = async (db: Db, profile: object = {}) =>
  (await createEvalUser(db, parse(profileInput, { diet: 'nonveg', allergens: [], city: 'Bengaluru', ...profile }))).user;

/** Resolves to the error code, or "OK" if nothing was thrown. */
export const codeOf = (p: Promise<unknown>) => p.then(() => 'OK', (e: AppError) => e.code ?? String(e));

let offset = 0;
clock.now = () => Date.now() + offset;
export const advance = (seconds: number) => { offset += seconds * 1000; };
