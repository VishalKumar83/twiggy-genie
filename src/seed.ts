import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Queryable } from './db.js';

const load = (file: string): string => readFileSync(join(process.cwd(), 'data', file), 'utf8');

/** Loads the supplied dataset, ids unchanged. */
export async function seed(q: Queryable) {
  await q.query(
    `INSERT INTO restaurants SELECT * FROM jsonb_to_recordset($1::jsonb) AS r(
      id text, name text, city text, cuisine text, description text, lat double precision, lng double precision,
      rating double precision, open_hours text, is_open boolean, price_band int)
     ON CONFLICT (id) DO NOTHING`,
    [load('restaurants.json')],
  );
  await q.query(
    `INSERT INTO dishes SELECT * FROM jsonb_to_recordset($1::jsonb) AS d(
      id text, restaurant_id text, name text, veg_type text, jain_friendly boolean, spice_level int,
      allergens jsonb, price int, prep_minutes int, rating double precision)
     ON CONFLICT (id) DO NOTHING`,
    [load('dishes.json')],
  );
}
