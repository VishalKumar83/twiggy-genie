import { mkdirSync } from 'node:fs';
import type { PGlite } from '@electric-sql/pglite';
import pg from 'pg';
import { config } from './config.js';
import { SCHEMA } from './schema.js';
import { seed } from './seed.js';

export type Row = Record<string, any>;
export interface Queryable {
  query<T extends object = Row>(sql: string, params?: unknown[]): Promise<T[]>;
}
export interface Db extends Queryable {
  tx<T>(fn: (q: Queryable) => Promise<T>): Promise<T>;
  close(): Promise<void>;
}

type Runner = { query(sql: string, params?: any[]): Promise<{ rows: any[] }> };
const queryable = (r: Runner): Queryable => ({ query: async (sql, params = []) => (await r.query(sql, params)).rows });

function fromPool(pool: pg.Pool): Db {
  return {
    ...queryable(pool),
    async tx(fn) {
      const client = await pool.connect();
      try {
        await client.query('BEGIN');
        const out = await fn(queryable(client));
        await client.query('COMMIT');
        return out;
      } catch (e) {
        await client.query('ROLLBACK').catch(() => {});
        throw e;
      } finally {
        client.release();
      }
    },
    close: () => pool.end(),
  };
}

function fromPglite(lite: PGlite): Db {
  return { ...queryable(lite), tx: (fn) => lite.transaction((t) => fn(queryable(t))), close: () => lite.close() };
}

async function initialise(db: Db) {
  for (const statement of SCHEMA) await db.query(statement);
  const [row] = await db.query('SELECT count(*)::int AS n FROM dishes');
  if (row!.n === 0) await db.tx(seed);
  return db;
}

/** Postgres when DATABASE_URL is set, otherwise an embedded Postgres (PGlite). */
export async function openDb(opts: { memory?: boolean } = {}): Promise<Db> {
  if (!opts.memory && config.databaseUrl) {
    const local = /@(localhost|127\.0\.0\.1)[:/]/.test(config.databaseUrl);
    const ssl = config.databaseCa ? { ca: config.databaseCa } : { rejectUnauthorized: false };
    return initialise(fromPool(new pg.Pool({ connectionString: config.databaseUrl, max: 5, ssl: local ? undefined : ssl })));
  }
  if (process.env.VERCEL) throw new Error('Set DATABASE_URL: the embedded database needs a disk, which Vercel does not have.');
  const { PGlite } = await import('@electric-sql/pglite');
  if (!opts.memory) mkdirSync(config.pgliteDir, { recursive: true });
  return initialise(fromPglite(await PGlite.create(opts.memory ? undefined : config.pgliteDir)));
}
