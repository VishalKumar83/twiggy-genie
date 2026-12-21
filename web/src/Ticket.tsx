import type { CartView, OrderView } from './api.js';

export const STATUS_TEXT: Record<OrderView['status'], string> = {
  PLACED: 'Order placed', ACCEPTED: 'The restaurant accepted your order', PREPARING: 'Your food is being prepared',
  OUT_FOR_DELIVERY: 'Your order is on its way', DELIVERED: 'Delivered. Enjoy!', CANCELLED: 'Order cancelled',
};
const STEPS = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'] as const;

export function CartTicket({ cart, busy, onQuantity, onShare, onCheckout }: {
  cart?: CartView; busy: boolean; onQuantity: (id: string, n: number) => void; onShare: () => void; onCheckout: () => void;
}) {
  if (!cart?.restaurant) return <section className="ticket" aria-label="Cart"><h2>Your cart</h2><p>Empty for now. Tell Genie what you would like.</p></section>;
  return (
    <section className="ticket" aria-label="Cart">
      <h2>{cart.restaurant.name}</h2>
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
      <p>{order.restaurant_name} · ₹{order.total}</p>
      {at >= 0 && <div className="steps" role="img" aria-label={`Step ${at + 1} of ${STEPS.length}`}>{STEPS.map((s, i) => <i key={s} data-done={i <= at} />)}</div>}
      {order.can_cancel && <button onClick={onCancel}>Cancel order</button>}
    </section>
  );
}
