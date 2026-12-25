/** The JSON the Python server sends. The same shapes are described in twiggy/schemas.py. */
export type Diet = 'veg' | 'jain' | 'eggetarian' | 'nonveg';

export interface User {
  id: string; email: string | null; name: string; city: string; address: string;
  lat: number; lng: number; diet: Diet; allergens: string[]; budget: number | null;
}

export interface CartItem {
  dish_id: string; name: string; quantity: number; unit_price: number; line_total: number;
  veg_type: string; spice_level: number; allergens: string[]; added_by: string | null;
}
export interface CartView {
  items: CartItem[]; restaurant: { restaurant_id: string; name: string; is_open: boolean } | null;
  total: number; currency: 'INR'; item_count: number; eta_minutes: number | null; over_budget: boolean; warnings: string[];
}

export interface OrderView {
  order_id: string; status: 'PLACED' | 'ACCEPTED' | 'PREPARING' | 'OUT_FOR_DELIVERY' | 'DELIVERED' | 'CANCELLED';
  restaurant_name: string; items: { dish_id: string; name: string; quantity: number; unit_price: number }[];
  total: number; eta_minutes: number; delivery_address: string; placed_at: string; can_cancel: boolean;
}

export type ChatEvent =
  | { type: 'tool'; id: number; name: string; args: Record<string, unknown>; status: 'running' | 'ok' | 'error'; summary?: string; ms?: number }
  | { type: 'text'; delta: string }
  | { type: 'retract'; text: string } // a cut-off answer is replaced by what came before it
  | { type: 'cart'; cart: CartView }
  | { type: 'order'; order: OrderView }
  | { type: 'awaiting'; confirmation: boolean }
  | { type: 'error'; message: string }
  | { type: 'done'; engine: 'llm' | 'rules' };
