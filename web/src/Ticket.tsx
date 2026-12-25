import type { CartView, OrderView } from './api.js';
import { Food, pictureOf } from './Thali.js';

export const STATUS_TEXT: Record<OrderView['status'], string> = {
  PLACED: 'Order placed', ACCEPTED: 'The restaurant accepted your order', PREPARING: 'Your food is being prepared',
  OUT_FOR_DELIVERY: 'Your order is on its way', DELIVERED: 'Delivered. Enjoy!', CANCELLED: 'Order cancelled',
};
const STEPS = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'] as const;

/** The dishes in the cart, served on a plate. */
export function Plate({ dishes }: { dishes: { id: string; name: string; quantity: number; spice?: number }[] }) {
  const shown = dishes.slice(0, 6);
  return (
    <div className="plate" data-few={shown.length < 4} aria-hidden="true">
      {shown.map((d, i) => {
        const angle = (i / shown.length) * 2 * Math.PI - Math.PI / 2;
        const out = shown.length === 1 ? 0 : shown.length < 4 ? 22 : 29;
        return <span key={d.id} className="pot" style={{ left: `${50 + out * Math.cos(angle)}%`, top: `${50 + out * Math.sin(angle)}%` }}>
          <Food picture={pictureOf(d.name, d.spice)} />{d.quantity > 1 && <b>{d.quantity}</b>}</span>;
      })}
    </div>
  );
}

export function CartTicket({ cart, busy, onQuantity, onShare, onCheckout }: {
  cart?: CartView; busy: boolean; onQuantity: (id: string, n: number) => void; onShare: () => void; onCheckout: () => void;
}) {
  if (!cart?.restaurant) return <section className="cart" aria-label="Cart"><h2>Your plate is empty</h2><Plate dishes={[]} /><p>Dishes land here when Genie adds them.</p></section>;
  return (
    <section className="cart" aria-label="Cart">
      <h2>{cart.restaurant.name}</h2>
      <Plate dishes={cart.items.map((i) => ({ id: i.dish_id, name: i.name, quantity: i.quantity, spice: i.spice_level }))} />
      <ul>
        {cart.items.map((i) => (
          <li key={i.dish_id}>
            <span><i className={`mark ${i.veg_type}`} title={i.veg_type} />{i.name}{i.added_by && <em> for {i.added_by}</em>}</span>
            <span>₹{i.line_total}</span>
            <div className="stepper">
              <button disabled={busy} onClick={() => onQuantity(i.dish_id, i.quantity - 1)} aria-label={`One less ${i.name}`}>−</button>
              <output>{i.quantity}</output>
              <button disabled={busy || i.quantity >= 20} onClick={() => onQuantity(i.dish_id, i.quantity + 1)} aria-label={`One more ${i.name}`}>+</button>
            </div>
          </li>
        ))}
      </ul>
      <p className="total"><span>Total</span><span>₹{cart.total}</span></p>
      <p>About {cart.eta_minutes} min. Delivery is free.</p>
      {cart.over_budget && <p className="warn">This is over your usual budget.</p>}
      <div className="row"><button className="primary" disabled={busy} onClick={onCheckout}>Review order</button><button onClick={onShare}>Order as a group</button></div>
    </section>
  );
}

export function OrderTracker({ order, onCancel }: { order: OrderView; onCancel: () => void }) {
  const at = STEPS.indexOf(order.status as (typeof STEPS)[number]);
  return (
    <section className="tracker" aria-label="Current order">
      <h2>{STATUS_TEXT[order.status]}</h2>
      <p>{order.restaurant_name}, ₹{order.total}</p>
      {at >= 0 && (
        <div className="road" role="img" aria-label={`Step ${at + 1} of ${STEPS.length}`} style={{ '--at': `${(at / (STEPS.length - 1)) * 100}%` } as React.CSSProperties}>
          <svg viewBox="0 0 46 40"><path d="M3 9h15v13H3z" fill="#ffb81c" /><path d="M9 30a8 8 0 0 1 16-2h6l-3-19h-5V6h8l4 22" fill="none" stroke="#fff" strokeWidth="4" strokeLinejoin="round" /><circle cx="12" cy="33" r="5" fill="#34130a" stroke="#fff" strokeWidth="3" /><circle cx="37" cy="33" r="5" fill="#34130a" stroke="#fff" strokeWidth="3" /></svg>
        </div>)}
      {order.can_cancel && <button onClick={onCancel}>Cancel order</button>}
    </section>
  );
}
