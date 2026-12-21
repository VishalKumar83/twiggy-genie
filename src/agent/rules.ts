import type { CartView } from '../cart.js';
import { catalog } from '../catalog.js';
import type { Db } from '../db.js';
import type { User } from '../profile.js';
import type { CallTool, ChatState } from './genie.js';

/**
 * A keyword planner over the same MCP tools. It runs when no model key is set or the model is down,
 * so ordering keeps working. It understands common English and Hinglish requests, not free conversation.
 */
interface Context {
  db: Db; user: User; message: string; state: ChatState; call: CallTool;
  say: (text: string) => void; preview: () => Promise<void>;
}

const NUMBERS: Record<string, number> = {
  one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, ek: 1, teen: 3, char: 4, paanch: 5,
};
const POSITIONS: Record<string, number> = { 1: 0, first: 0, pehla: 0, 2: 1, second: 1, doosra: 1, 3: 2, third: 2, teesra: 2 };
const CUISINES: [RegExp, string][] = [
  [/\bchinese\b/, 'Chinese'], [/\bsouth indian\b/, 'South Indian'], [/\b(north indian|punjabi)\b/, 'North Indian'],
  [/\b(street food|chaat|snacks?)\b/, 'Street Food'], [/\b(healthy|light|halka)\b/, 'Healthy'], [/\bseafood\b/, 'Seafood'],
  [/\b(desserts?|sweets?|meetha|mithai)\b/, 'Desserts'],
];
const SEAFOOD = ['prawn', 'crab', 'fish'];
const NOT_DISH_WORDS = new Set(['veg', 'special', 'combo', 'large', 'regular', 'coastal', 'bowl']);
const stem = (w: string) => (w.length > 3 && w.endsWith('s') ? w.slice(0, -1) : w);
const tokens = (s: string) => (s.toLowerCase().match(/[a-z]+/g) ?? []).map(stem);

export function understand(message: string, vocabulary: Set<string>) {
  let t = ` ${message.toLowerCase()} `;
  const take = (re: RegExp) => {
    const m = re.exec(t);
    if (m) t = t.replace(m[0], ' ');
    return m ? Number(m[1]) : undefined;
  };
  const eta = take(/(?:\b(?:in|within|under)\s+)?(\d{1,3})\s*(?:minutes?|mins?)\b/);
  const limit =
    take(/\b(?:under|below|less than|within|up ?to|max(?:imum)?)\s*(?:rs\.?|₹|inr)?\s*(\d{2,5})\b/) ??
    take(/(\d{2,5})\s*(?:rs\.?|rupees|rupaye|₹)?\s*(?:se kam|ke andar|or less)/);
  // Words about what to avoid must not be read as dishes to look for.
  t = t.replace(/\b(?:no|without|allergic to|bina)\s+\w+|\b\w+[\s-]free\b/g, ' ');
  const mild = /\b(less spicy|not (?:too )?spicy|mild|kam (?:teekha|tikha|mirch))\b/.test(t);
  const spicy = !mild && /\b(spicy|teekha|tikha|fiery)\b/.test(t);
  const digits = /\b(\d{1,2})\b/.exec(t)?.[1];
  const word = tokens(t).find((w) => w in NUMBERS);
  return {
    eta, limit, mild, spicy,
    terms: [...new Set(tokens(t))].filter((w) => vocabulary.has(w) && !NOT_DISH_WORDS.has(w)),
    quantity: digits ? Number(digits) : word ? NUMBERS[word] : undefined,
    cuisine: CUISINES.find(([re]) => re.test(t))?.[1],
  };
}

export async function runRules({ db, user, message, state, call, say, preview }: Context): Promise<void> {
  const { dishes, restaurants } = await catalog(db);
  const vocabulary = new Set([...dishes.values()].flatMap((d) => tokens(d.name)));
  const text = message.toLowerCase();
  const options = state.options;
  state.options = [];

  const add = async (args: Record<string, unknown>) => {
    const r = await call('add_to_cart', args);
    if (!r.ok) say(r.error.message);
    return r.ok;
  };

  /** Offers up to three suitable dishes: part of the name, then the same kind of food, then anything that fits. */
  const offerClosest = async (reason: string, terms: string[], limits: object, quantity: number) => {
    const attempts = [
      ...terms.map((query) => ({ query })),
      ...(terms.some((t) => SEAFOOD.includes(t)) ? [{ cuisine: 'Seafood' }] : []),
      {},
    ];
    for (const attempt of attempts) {
      const r = await call('search_restaurants', { ...attempt, ...limits, limit: 3 });
      if (!r.ok || !r.data.restaurants.length) continue;
      state.options = r.data.restaurants.map(({ name, dishes: [d] }: any) =>
        ({ dish_id: d.dish_id, quantity, name: `${d.name} from ${name}, ₹${d.price}` }));
      break;
    }
    say(state.options.length
      ? `${reason} The closest I can offer that suits you:\n${state.options.map((o, i) => `${i + 1}. ${o.name}`).join('\n')}\nWould you like one of these?`
      : `${reason} Would you like to change something?`);
  };

  if (/\bcancel\b/.test(text)) {
    const r = await call('track_order');
    const target = r.ok && r.data.orders.find((o: any) => o.can_cancel);
    if (!target) return say('You have no order that can still be cancelled.');
    const done = await call('cancel_order', { order_id: target.order_id });
    return say(done.ok ? `Your order from ${target.restaurant_name} is cancelled.` : done.error.message);
  }
  if (/\b(track|status|where is|where's|kahan)\b/.test(text)) {
    const r = await call('track_order');
    const o = r.ok && r.data.orders[0];
    return say(o ? `Your order from ${o.restaurant_name} is ${o.status.replace(/_/g, ' ').toLowerCase()}.` : 'You have no orders yet.');
  }
  if (/\busual\b/.test(text)) {
    const r = await call('track_order');
    const past = r.ok && r.data.orders.find((o: any) =>
      o.status !== 'CANCELLED' && (!/\bfrom\b/.test(text) || text.includes(o.restaurant_name.toLowerCase())));
    if (!past) return say("I don't have a past order like that yet. What would you like to eat?");
    for (const [i, item] of past.items.entries())
      if (!(await add({ dish_id: item.dish_id, quantity: item.quantity, replace_cart: i === 0 }))) return;
    return preview();
  }

  const picked = /^\W*(?:the |option |number )?(1|2|3|first|second|third|pehla|doosra|teesra)(?: one| wala)?\W*$/.exec(text)?.[1];
  const option = picked && options[POSITIONS[picked]!];
  if (option) {
    if (await add({ dish_id: option.dish_id, quantity: option.quantity, replace_cart: true })) await preview();
    return;
  }

  const viewed = await call('view_cart');
  const cart: CartView | null = viewed.ok && viewed.data.items.length ? viewed.data : null;
  const place = [...restaurants.values()].find((r) => r.city === user.city && text.includes(r.name.toLowerCase()));
  // The digits in a name such as "Spice House 7" are not a quantity.
  const ask = understand(place ? text.replace(place.name.toLowerCase(), ' ') : text, vocabulary);
  /** The cart item the user mentions, or the last one added. */
  const mentioned = () => cart!.items.find((i) => ask.terms.some((t) => tokens(i.name).includes(t))) ?? cart!.items.at(-1)!;

  if (cart && /\b(remove|hata|hatao|delete)\b/.test(text)) {
    if (!(await add({ dish_id: mentioned().dish_id, quantity: 0, mode: 'set' }))) return;
    return cart.items.length > 1 ? preview() : say('Removed. Your cart is empty now. What would you like instead?');
  }

  if (/\b(swap|replace|change|instead)\b/.test(text) || (cart && ask.mild && !ask.terms.length)) {
    if (!cart) return say('Your cart is empty. What would you like to order?');
    const old = mentioned();
    const wanted = tokens(/\b(?:for|with|to)\b(.*)$/.exec(text)?.[1] ?? '').filter((w) => vocabulary.has(w) && !NOT_DISH_WORDS.has(w));
    if (ask.limit) state.limits.price = ask.limit;
    const { price = Infinity, eta = Infinity } = state.limits;
    const others = cart.total - old.line_total;
    const menu = await call('get_menu', { restaurant_id: cart.restaurant!.restaurant_id });
    if (!menu.ok) return say(menu.error.message);
    const next = menu.data.dishes
      .filter((d: any) => d.dish_id !== old.dish_id && wanted.every((w) => tokens(d.name).includes(w)))
      .filter((d: any) => (!ask.mild || d.spice_level < old.spice_level) && (!ask.spicy || d.spice_level >= 3))
      .filter((d: any) => others + d.price * old.quantity <= price && d.eta_minutes <= eta)
      .sort((a: any, b: any) => b.rating - a.rating)[0];
    if (!next) return say(`${cart.restaurant!.name} has nothing like that${price < Infinity ? ` within ₹${price}` : ''} for you. Which dish should I look for elsewhere?`);
    if (!(await add({ dish_id: next.dish_id, quantity: old.quantity, mode: 'set' }))) return;
    if (!(await add({ dish_id: old.dish_id, quantity: 0, mode: 'set' }))) return;
    say(`Swapped ${old.name} for ${next.name}.\n\n`);
    return preview();
  }

  // "From" with a name nobody has: say so, rather than guess or read its number as a quantity.
  const unknownPlace = !place && !ask.cuisine && !ask.terms.length ? /\bfrom\s+([a-z][\w' ]*?)\s*(?:[,.?!]|$)/.exec(text)?.[1] : undefined;
  if (unknownPlace) return offerClosest(`I can't find a restaurant called "${unknownPlace}" in ${user.city}.`, [], {}, 1);

  const searchable = place || ask.terms.length || ask.cuisine || ask.spicy || ask.mild || ask.limit || ask.eta || /\bjain\b/.test(text);
  if (!searchable) {
    if (cart && ask.quantity) {
      if (await add({ dish_id: cart.items.at(-1)!.dish_id, quantity: ask.quantity, mode: 'set' })) await preview();
      return;
    }
    if (cart && /\b(order|checkout|done|yes|confirm)\b/.test(text)) return preview();
    return say(ask.quantity
      ? `Which dish would you like ${ask.quantity} of?`
      : 'What are you in the mood for: something spicy, something light, or a particular dish?');
  }

  const quantity = ask.quantity ?? 1;
  const perDish = ask.limit && ask.limit / quantity;
  const adding = Boolean(cart) && /\b(add|also|aur|bhi)\b/.test(text);
  if (!adding) state.limits = { price: ask.limit, eta: ask.eta };
  let choice: { dish_id: string } | undefined;
  let unsafeHidden = false;
  if (place && !ask.terms.length) {
    if (!place.is_open) return say(`${place.name} is closed right now. Would you like the same kind of food from somewhere else?`);
    const menu = await call('get_menu', { restaurant_id: place.id });
    if (!menu.ok) return say(menu.error.message);
    choice = menu.data.dishes
      .filter((d: any) => d.price <= (perDish ?? user.budget ?? Infinity))
      .sort((a: any, b: any) => b.rating - a.rating)[0];
    unsafeHidden = menu.data.hidden_unsafe_dishes > 0;
  } else {
    const found = await call('search_restaurants', {
      query: [...ask.terms, ...(place ? [place.name] : [])].join(' ') || undefined, cuisine: ask.cuisine,
      max_price: perDish, max_eta_minutes: ask.eta, min_spice: ask.spicy ? 3 : undefined, max_spice: ask.mild ? 1 : undefined, limit: 20,
    });
    if (!found.ok) return say(found.error.message);
    const list = found.data.restaurants;
    const same = adding && list.find((r: any) => r.restaurant_id === cart!.restaurant!.restaurant_id);
    if (adding && list.length && !same)
      return say(`${cart!.restaurant!.name} does not have that for you, and one order comes from one restaurant. Would you like something else from there?`);
    choice = (same || list[0])?.dishes[0];
    unsafeHidden = found.data.hidden_for_safety.allergen + found.data.hidden_for_safety.diet > 0;
  }

  if (choice) {
    if (await add({ dish_id: choice.dish_id, quantity, replace_cart: !adding })) await preview();
    return;
  }

  const allergies = user.allergens.length ? `allergies (${user.allergens.join(', ').replace(/_/g, ' ')}) or ` : '';
  const reason = unsafeHidden
    ? `Everything I found for that conflicts with your ${allergies}${user.diet} diet, so I won't add it.`
    : `I could not find an open restaurant in ${user.city} that matches all of that.`;
  return offerClosest(reason, ask.terms, { max_price: perDish, max_eta_minutes: ask.eta }, quantity);
}
