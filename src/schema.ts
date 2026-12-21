/** Idempotent, so it can run at every start. */
export const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS restaurants (
    id text PRIMARY KEY, name text NOT NULL, city text NOT NULL, cuisine text NOT NULL,
    description text NOT NULL, lat double precision NOT NULL, lng double precision NOT NULL,
    rating double precision NOT NULL, open_hours text NOT NULL, is_open boolean NOT NULL,
    price_band int NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS dishes (
    id text PRIMARY KEY, restaurant_id text NOT NULL REFERENCES restaurants(id), name text NOT NULL,
    veg_type text NOT NULL CHECK (veg_type IN ('veg','egg','nonveg')), jain_friendly boolean NOT NULL,
    spice_level int NOT NULL, allergens jsonb NOT NULL, price int NOT NULL CHECK (price > 0),
    prep_minutes int NOT NULL, rating double precision NOT NULL)`,
  `CREATE INDEX IF NOT EXISTS dishes_restaurant ON dishes(restaurant_id)`,
  `CREATE TABLE IF NOT EXISTS users (
    id text PRIMARY KEY, email text UNIQUE, password_hash text, name text NOT NULL,
    city text NOT NULL, address text NOT NULL, lat double precision NOT NULL, lng double precision NOT NULL,
    diet text NOT NULL CHECK (diet IN ('veg','jain','eggetarian','nonveg')),
    allergens jsonb NOT NULL DEFAULT '[]', budget int CHECK (budget > 0),
    is_eval boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS tokens (
    token_hash text PRIMARY KEY, user_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('session','mcp')), expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS cart_items (
    user_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE, dish_id text NOT NULL REFERENCES dishes(id),
    quantity int NOT NULL CHECK (quantity BETWEEN 1 AND 20), added_by text, added_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, dish_id))`,
  `CREATE TABLE IF NOT EXISTS confirmations (
    id text PRIMARY KEY, user_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    stage int NOT NULL DEFAULT 1 CHECK (stage IN (1,2)), fingerprint text NOT NULL, total int NOT NULL,
    expires_at timestamptz NOT NULL, used_at timestamptz, created_at timestamptz NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS orders (
    id text PRIMARY KEY, user_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id text NOT NULL REFERENCES restaurants(id),
    confirmation_id text NOT NULL UNIQUE REFERENCES confirmations(id),
    status text NOT NULL CHECK (status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')),
    total int NOT NULL, eta_minutes int NOT NULL, address text NOT NULL, items jsonb NOT NULL,
    placed_at timestamptz NOT NULL, updated_at timestamptz NOT NULL)`,
  `CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id, placed_at DESC)`,
  `CREATE TABLE IF NOT EXISTS chats (
    user_id text PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, state jsonb NOT NULL, updated_at timestamptz NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS group_links (
    code text PRIMARY KEY, host_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id text NOT NULL REFERENCES restaurants(id), expires_at timestamptz NOT NULL)`,
  // Hosts such as Supabase publish the public schema through their own API. With row security on and no
  // policies, only this service, which owns the tables, can read them.
  ...['restaurants', 'dishes', 'users', 'tokens', 'cart_items', 'confirmations', 'orders', 'chats', 'group_links'].map(
    (table) => `ALTER TABLE ${table} ENABLE ROW LEVEL SECURITY`),
];
