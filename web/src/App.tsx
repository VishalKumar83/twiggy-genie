import { useCallback, useEffect, useRef, useState } from 'react';
import { ProfileDialog, Welcome } from './Account.js';
import { api, ApiError, guest, returning, stream, type CartView, type ChatEvent, type OrderView, type User } from './api.js';
import { CartTicket, OrderTracker, STATUS_TEXT } from './Ticket.js';
import { ThaliPicker, type Bowl } from './Thali.js';
import { useVoice } from './voice.js';

type ToolEvent = Extract<ChatEvent, { type: 'tool' }>;
interface Entry { from: 'user' | 'genie' | 'update'; text: string; tools?: ToolEvent[] }
interface Ideas { greeting: string; weather: string | null; prompts: string[]; bowls: Bowl[] }

export function App() {
  const [user, setUser] = useState<User | null | undefined>(() => (returning.get() ? undefined : null));
  const [wish, setWish] = useState<string>(); // the bowl tapped on the welcome page
  // The answer never replaces a user who signed in while it was on its way.
  useEffect(() => { api('GET', '/me').then((r) => setUser((u) => u ?? r.user), () => setUser((u) => u ?? null)); }, []);
  useEffect(() => { if (user?.email) returning.set(true); }, [user]);
  const logout = async () => {
    await api('POST', '/auth/logout').catch(() => {});
    guest.set(null);
    returning.set(false);
    setUser(null);
  };
  if (user === undefined) return <p className="loading" role="status">Opening Twiggy…</p>;
  return user ? <Genie key={user.id} user={user} wish={wish} onUser={setUser} onLogout={logout} /> : <Welcome wish={wish} onWish={setWish} onUser={setUser} />;
}

function Trace({ tools }: { tools: ToolEvent[] }) {
  const failed = tools.filter((t) => t.status === 'error').length;
  const running = tools.find((t) => t.status === 'running');
  return (
    <details className="trace">
      <summary>{running ? `Running ${running.name}…` : `${tools.length} tool ${tools.length === 1 ? 'call' : 'calls'}${failed ? `, ${failed} refused` : ''}`}</summary>
      <ol>{tools.map((t) => {
        const args = Object.entries(t.args).filter(([, v]) => v !== undefined);
        return (
          <li key={t.id} data-status={t.status}>
            <code>{t.name}({args.map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(', ')})</code>
            {t.summary && <span>{t.summary}{t.ms !== undefined && ` (${t.ms} ms)`}</span>}
          </li>);
      })}</ol>
    </details>
  );
}

function Genie({ user, wish, onUser, onLogout }: { user: User; wish?: string; onUser: (u: User) => void; onLogout: () => void }) {
  const [log, setLog] = useState<Entry[]>([]);
  const [cart, setCart] = useState<CartView>();
  const [order, setOrder] = useState<OrderView>();
  const [ideas, setIdeas] = useState<Ideas>();
  const [awaiting, setAwaiting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState('');
  const [editing, setEditing] = useState(false);
  const [ready, setReady] = useState(false); // the earlier chat has been read
  const asked = useRef(false);
  const end = useRef<HTMLDivElement>(null);
  const post = useCallback((entry: Entry) => setLog((l) => [...l, entry]), []);
  const problem = useCallback((text: string) => post({ from: 'update', text }), [post]);

  useEffect(() => {
    api('GET', '/chat').then((c) => {
      setLog(c.transcript.map((t: any) => ({ from: t.role, text: t.text })));
      setAwaiting(c.awaiting_confirmation);
      setReady(true);
    }).catch((e) => problem(e.message));
    api('GET', '/cart').then(setCart).catch(() => {});
    api('GET', '/orders').then((r) => setOrder(r.orders.find((o: OrderView) => !['DELIVERED', 'CANCELLED'].includes(o.status)))).catch(() => {});
    api('GET', '/suggestions').then(setIdeas).catch(() => {});
  }, [problem]);
  useEffect(() => scrollTo(0, 0), []); // a phone may still be scrolled down from the welcome page
  useEffect(() => { if (log.length) end.current?.scrollIntoView({ block: 'end' }); }, [log, awaiting]);

  // Follow the current order and post each change into the chat.
  const orderId = order?.order_id;
  useEffect(() => {
    if (!orderId) return;
    let live = true;
    let last: string | undefined;
    void (async () => {
      while (live && last !== 'DELIVERED' && last !== 'CANCELLED') {
        await stream<OrderView>('GET', `/orders/${orderId}/stream`, undefined, (o) => {
          if (!live) return;
          setOrder(o);
          if (last && last !== o.status) post({ from: 'update', text: `${STATUS_TEXT[o.status]} (${o.restaurant_name})` });
          last = o.status;
        }).catch(() => new Promise((r) => setTimeout(r, 4000)));
      }
    })();
    return () => { live = false; };
  }, [orderId, post]);

  const voice = useVoice({
    onHearing: setDraft,
    // Never drop what was said: if Genie is still busy, keep it in the box, ready to send.
    onHeard: (heard) => { if (busy) setDraft(heard); else void say(heard); },
    onProblem: problem,
  });

  async function say(message: string) {
    const text = message.trim();
    if (!text || busy) return;
    setDraft('');
    setBusy(true);
    setAwaiting(false);
    setLog((l) => [...l, { from: 'user', text }, { from: 'genie', text: '', tools: [] }]);
    const amend = (fn: (e: Entry) => Entry) => setLog((l) => {
      const at = l.findLastIndex((e) => e.from === 'genie');
      return l.map((e, i) => (i === at ? fn(e) : e));
    });
    let reply = '';
    try {
      await stream<ChatEvent>('POST', '/chat', { message: text }, (e) => {
        switch (e.type) {
          case 'text': reply += e.delta; amend((m) => ({ ...m, text: m.text + e.delta })); break;
          case 'retract': reply = e.text; amend((m) => ({ ...m, text: e.text })); break;
          case 'tool': amend((m) => ({ ...m, tools: [...m.tools!.filter((t) => t.id !== e.id), e] })); break;
          case 'cart': setCart(e.cart); break;
          case 'order': setOrder(e.order); break;
          case 'awaiting': setAwaiting(e.confirmation); break;
          case 'error': amend((m) => ({ ...m, text: e.message })); break;
        }
      });
      voice.speak(reply);
    } catch (e) {
      amend((m) => ({ ...m, text: (e as Error).message }));
      if (e instanceof ApiError && e.status === 401) onLogout();
    } finally { setBusy(false); }
  }

  // Order the bowl that was tapped on the welcome page, if this user can have it.
  const wished = ideas?.bowls.find((b) => b.key === wish);
  useEffect(() => {
    if (!ready || !wished || log.length || asked.current) return;
    asked.current = true;
    void say(wished.ask[0]!.toUpperCase() + wished.ask.slice(1));
  });

  const setQuantity = async (dish_id: string, quantity: number) => {
    try {
      setCart(await api('POST', '/cart/items', { dish_id, quantity, mode: 'set' }));
      setAwaiting(false);
    } catch (e) { problem((e as Error).message); }
  };
  const share = async () => {
    try {
      const link = `${location.origin}/g/${(await api('POST', '/groups')).code}`;
      await navigator.clipboard.writeText(link).then(
        () => problem('Group link copied. Friends can add dishes for the next 3 hours.'), () => problem(`Share this link: ${link}`));
    } catch (e) { problem((e as Error).message); }
  };
  const cancel = async () => {
    try { setOrder(await api('POST', `/orders/${orderId}/cancel`)); } catch (e) { problem((e as Error).message); }
  };
  const clear = async () => {
    await api('DELETE', '/chat').catch(() => {});
    setLog([]);
    setAwaiting(false);
  };

  return (
    <div className="app">
      <header>
        <p className="brand">Twiggy <b>Genie</b></p>
        <nav>
          {log.length > 0 && <button className="quiet" onClick={clear}>New chat</button>}
          <button className="quiet" aria-pressed={voice.speaks} onClick={voice.toggleSpeech}>{voice.speaks ? 'Voice on' : 'Voice off'}</button>
          <button className="quiet" onClick={() => setEditing(true)}><i className={`mark ${user.diet}`} title={user.diet} />{user.name}, {user.city}</button>
        </nav>
      </header>
      <main className="chat">
        <div className="log" aria-live="polite">
          {log.length === 0 && ready && ideas && !wished && (
            <div className="empty">
              <h1>{ideas.greeting}, {user.name}. Fill your thali.</h1>
              {ideas.weather && <p className="weather">{ideas.weather} <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather by Open-Meteo</a></p>}
              {wish && <p>Nothing like that in {user.city} fits your diet, allergies and budget right now. These do:</p>}
              {ideas.bowls.length > 0 && <ThaliPicker bowls={ideas.bowls} budget={user.budget} onAsk={say} />}
              <div className="chips">{ideas.prompts.map((p) => <button key={p} onClick={() => say(p)}>{p}</button>)}</div>
            </div>
          )}
          {log.map((e, i) => (
            <article key={i} className={e.from}>
              {e.tools && e.tools.length > 0 && <Trace tools={e.tools} />}
              {e.text ? <p>{e.text}</p> : <p className="thinking"><i />Looking…</p>}
            </article>
          ))}
          {awaiting && !busy && (
            <div className="confirm"><button className="primary" onClick={() => say('yes')}>Yes, place it</button><button onClick={() => say('no')}>Not now</button></div>
          )}
          <div ref={end} />
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void say(draft); }}>
          <input value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={1000} aria-label="Message Genie"
            placeholder={voice.writing ? 'Writing down what you said…' : voice.ready ? 'Listening…' : voice.listening ? 'Opening the microphone…' : 'Try “kuch teekha 250 se kam”'} />
          {voice.canListen && <button type="button" aria-pressed={voice.listening} data-ready={voice.ready} disabled={voice.writing || (busy && !voice.listening)} onClick={voice.toggleMic}>{voice.listening ? 'Stop' : 'Speak'}</button>}
          <button className="primary" disabled={busy || !draft.trim()}>Send</button>
        </form>
      </main>
      <aside>
        {order && <OrderTracker order={order} onCancel={cancel} />}
        <CartTicket cart={cart} busy={busy} onQuantity={setQuantity} onShare={share} onCheckout={() => say('checkout')} />
      </aside>
      {editing && <ProfileDialog user={user} onSave={onUser} onClose={() => setEditing(false)} onLogout={onLogout} />}
    </div>
  );
}
