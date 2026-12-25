import { useCallback, useEffect, useState } from 'react';
import { api } from './api.js';
import { Food, pictureOf } from './Thali.js';
import { Plate } from './Ticket.js';

interface Group {
  host_name: string; restaurant: { name: string; cuisine: string }; total: number;
  dishes: { dish_id: string; name: string; price: number; veg_type: string; spice_level: number; allergens: string[] }[];
  items: { name: string; quantity: number; line_total: number; added_by: string | null }[];
}

/** What friends see when they open a shared cart link. No account needed. */
export function GroupPage({ code }: { code: string }) {
  const [group, setGroup] = useState<Group>();
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  const load = useCallback(() => api<Group>('GET', `/groups/${code}`).then(setGroup, (e) => setNote(e.message)), [code]);
  useEffect(() => {
    void load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [load]);

  if (!group) return <main className="group"><h1>Group order</h1><p role="status">{note || 'Opening the shared cart…'}</p></main>;
  const add = async (dish_id: string, dish: string) => {
    if (!name.trim()) return setNote('Enter your name first, so your host knows who wants what.');
    try {
      setGroup(await api('POST', `/groups/${code}/items`, { guest: name.trim(), dish_id }));
      setNote(`Added ${dish}.`);
    } catch (e) { setNote((e as Error).message); }
  };
  return (
    <main className="group">
      <h1>{group.host_name} is ordering from {group.restaurant.name}</h1>
      <p>Pick what you want and it goes into the shared cart. {group.host_name} reviews and places the order.</p>
      <label className="field">Your name<input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} autoComplete="given-name" /></label>
      <p className="note" role="status">{note}</p>
      <div className="group-columns">
        <ul className="dishes">
          {group.dishes.map((d) => (
            <li key={d.dish_id}>
              <span className="pot"><Food picture={pictureOf(d.name, d.spice_level)} /></span>
              <div>
                <strong>{d.name}</strong>
                <small>₹{d.price}{d.spice_level > 0 && `, spice ${d.spice_level}/5`}{d.allergens.length > 0 && `, contains ${d.allergens.join(', ').replace(/_/g, ' ')}`}</small>
              </div>
              <button onClick={() => add(d.dish_id, d.name)} aria-label={`Add ${d.name}`}>Add</button>
            </li>
          ))}
        </ul>
        <section className="cart" aria-label="Shared cart">
          <h2>Shared cart</h2>
          <Plate dishes={group.items.map((i) => ({ id: `${i.name}${i.added_by}`, name: i.name, quantity: i.quantity }))} />
          <ul>{group.items.map((i) => <li key={i.name + i.added_by}><span>{i.quantity} × {i.name}{i.added_by && <em> for {i.added_by}</em>}</span><span>₹{i.line_total}</span></li>)}</ul>
          <p className="total"><span>Total</span><span>₹{group.total}</span></p>
        </section>
      </div>
    </main>
  );
}
