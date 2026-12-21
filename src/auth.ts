import { createHash, randomBytes, randomUUID, scrypt, timingSafeEqual } from 'node:crypto';
import { promisify } from 'node:util';
import { clock } from './config.js';
import type { Db, Queryable, Row } from './db.js';
import { AppError } from './errors.js';
import { CITIES, type ProfileInput, type User } from './profile.js';

const scryptAsync = promisify(scrypt) as (p: string, s: Buffer, n: number) => Promise<Buffer>;
const sha256 = (v: string) => createHash('sha256').update(v).digest('hex');
const DAY = 86_400_000;

async function hashPassword(password: string) {
  const salt = randomBytes(16);
  return `${salt.toString('hex')}:${(await scryptAsync(password, salt, 64)).toString('hex')}`;
}
async function verifyPassword(password: string, stored: string) {
  const [salt, hash] = stored.split(':');
  return timingSafeEqual(await scryptAsync(password, Buffer.from(salt!, 'hex'), 64), Buffer.from(hash!, 'hex'));
}
/** Compared against when an email is unknown, so both cases take the same time. */
const decoyHash = hashPassword(randomUUID());

const toUser = (r: Row): User => ({
  id: r.id, email: r.email, name: r.name, city: r.city, address: r.address, lat: r.lat, lng: r.lng,
  diet: r.diet, allergens: r.allergens, budget: r.budget,
});

async function insertUser(q: Queryable, p: ProfileInput, email: string | null, passwordHash: string | null): Promise<User> {
  const city = p.city ?? 'Bengaluru';
  const at = CITIES[city]!;
  const [row] = await q.query(
    `INSERT INTO users (id,email,password_hash,name,city,address,lat,lng,diet,allergens,budget,is_eval,created_at)
     VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb,$11,$12,$13) RETURNING *`,
    [randomUUID(), email, passwordHash, p.name ?? 'Guest', city, p.address ?? `City Centre, ${city}`,
      p.lat ?? at.lat, p.lng ?? at.lng, p.diet ?? 'veg', JSON.stringify(p.allergens ?? []), p.budget ?? null,
      email === null, new Date(clock.now())],
  );
  return toUser(row!);
}

/** Tokens are random and only their hash is stored, so a leaked database does not leak access. */
async function issueToken(q: Queryable, userId: string, kind: 'session' | 'mcp', days: number) {
  const token = `twg_${kind}_${randomBytes(32).toString('base64url')}`;
  await q.query('INSERT INTO tokens (token_hash,user_id,kind,expires_at,created_at) VALUES ($1,$2,$3,$4,$5)', [
    sha256(token), userId, kind, new Date(clock.now() + days * DAY), new Date(clock.now()),
  ]);
  return token;
}

export async function signUp(db: Db, email: string, password: string, profile: ProfileInput) {
  const hash = await hashPassword(password);
  return db.tx(async (q) => {
    const taken = await q.query('SELECT 1 FROM users WHERE email=$1', [email]);
    if (taken.length) throw new AppError('EMAIL_TAKEN', 'An account with this email already exists.', 409);
    const user = await insertUser(q, profile, email, hash);
    return { user, token: await issueToken(q, user.id, 'session', 7) };
  });
}

export async function logIn(db: Db, email: string, password: string) {
  const [row] = await db.query('SELECT * FROM users WHERE email=$1', [email]);
  const ok = await verifyPassword(password, row?.password_hash ?? (await decoyHash));
  if (!row || !ok) throw new AppError('BAD_CREDENTIALS', 'Email or password is incorrect.', 401);
  return { user: toUser(row), token: await issueToken(db, row.id, 'session', 7) };
}

/** A throwaway user for automated tests. It has no email or password, so it cannot log in. */
export async function createEvalUser(db: Db, profile: ProfileInput) {
  return db.tx(async (q) => {
    const user = await insertUser(q, profile, null, null);
    return { user, token: await issueToken(q, user.id, 'mcp', 1) };
  });
}

/** Issuing a new MCP token revokes the previous one. */
export async function rotateMcpToken(db: Db, userId: string) {
  return db.tx(async (q) => {
    await q.query("DELETE FROM tokens WHERE user_id=$1 AND kind='mcp'", [userId]);
    return issueToken(q, userId, 'mcp', 30);
  });
}

export async function userFromToken(db: Db, token: string | undefined): Promise<User> {
  const [row] = token
    ? await db.query('SELECT u.* FROM tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=$1 AND t.expires_at>$2',
        [sha256(token), new Date(clock.now())])
    : [];
  if (!row) throw new AppError('UNAUTHENTICATED', 'A valid bearer token is required.', 401);
  return toUser(row);
}

export const revokeToken = (db: Db, token: string) => db.query('DELETE FROM tokens WHERE token_hash=$1', [sha256(token)]);

export async function updateProfile(db: Db, user: User, p: ProfileInput): Promise<User> {
  const city = p.city ?? user.city;
  const at = city !== user.city ? CITIES[city]! : user;
  const address = p.address ?? (city !== user.city ? `City Centre, ${city}` : user.address);
  const budget = p.budget === undefined ? user.budget : p.budget;
  const [row] = await db.query(
    `UPDATE users SET name=$2,city=$3,address=$4,lat=$5,lng=$6,diet=$7,allergens=$8::jsonb,budget=$9 WHERE id=$1 RETURNING *`,
    [user.id, p.name ?? user.name, city, address, p.lat ?? at.lat, p.lng ?? at.lng, p.diet ?? user.diet,
      JSON.stringify(p.allergens ?? user.allergens), budget],
  );
  return toUser(row!);
}
