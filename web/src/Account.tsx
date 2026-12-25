import { useState, type FormEvent } from 'react';
import { api, guest, type User } from './api.js';
import { Food, Thali } from './Thali.js';

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const DIETS = [['veg', 'Vegetarian'], ['jain', 'Jain'], ['eggetarian', 'Eggetarian'], ['nonveg', 'Non-vegetarian']] as const;
const ALLERGENS = ['peanut', 'tree_nut', 'dairy', 'gluten', 'soy', 'egg', 'shellfish'];

/** One tap starts a new guest with one of these, so a visitor can try the safety rules without filling in a form. */
const STARTERS = [
  { name: 'Asha', label: 'Vegetarian, peanut allergy', where: 'Bengaluru, ₹500 budget', diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 },
  { name: 'Jinesh', label: 'Jain', where: 'Mumbai, ₹600 budget', diet: 'jain', allergens: [], city: 'Mumbai', budget: 600 },
  { name: 'Rahul', label: 'Non-vegetarian, shellfish allergy', where: 'Chennai, no budget', diet: 'nonveg', allergens: ['shellfish'], city: 'Chennai', budget: null },
];

const BOWLS = ([['spicy', 'Spicy', 'something spicy'], ['sweet', 'Sweet', 'something sweet'], ['mild', 'Mild', 'something mild'], ['dosa', 'Dosa', 'a dosa'],
  ['biryani', 'Biryani', 'biryani'], ['street', 'Street food', 'street food']] as const).map(([key, label, ask]) => ({ key, label, ask, from: 0 }));

function readProfile(form: FormData) {
  const text = (k: string) => String(form.get(k) ?? '').trim();
  return {
    ...(text('name') && { name: text('name') }), ...(text('address') && { address: text('address') }),
    city: text('city'), diet: text('diet'), budget: text('budget') ? Number(text('budget')) : null,
    allergens: ALLERGENS.filter((a) => form.has(`allergen_${a}`)),
  };
}

function ProfileFields({ user }: { user?: User }) {
  return (
    <>
      <label className="field">Name<input name="name" defaultValue={user?.name} maxLength={80} autoComplete="name" /></label>
      <div className="pair">
        <label className="field">City<select name="city" defaultValue={user?.city}>{CITIES.map((c) => <option key={c}>{c}</option>)}</select></label>
        <label className="field">Budget per order (₹)<input name="budget" type="number" min={1} max={100000} defaultValue={user?.budget ?? ''} placeholder="No limit" /></label>
      </div>
      <label className="field">Delivery address<input name="address" defaultValue={user?.address} minLength={3} maxLength={300} autoComplete="street-address" /></label>
      <fieldset><legend>Diet</legend>
        <div className="choices">{DIETS.map(([value, label]) => (
          <label key={value}><input type="radio" name="diet" value={value} defaultChecked={(user?.diet ?? 'veg') === value} />{label}</label>))}</div>
      </fieldset>
      <fieldset><legend>Allergies. Genie never adds a dish that lists these.</legend>
        <div className="choices">{ALLERGENS.map((a) => (
          <label key={a}><input type="checkbox" name={`allergen_${a}`} defaultChecked={user?.allergens.includes(a)} />{a.replace('_', ' ')}</label>))}</div>
      </fieldset>
    </>
  );
}

export function Welcome({ wish, onWish, onUser }: { wish?: string; onWish: (key: string) => void; onUser: (u: User) => void }) {
  const [mode, setMode] = useState<'guest' | 'signup' | 'login'>('guest');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const craving = BOWLS.find((b) => b.key === wish);
  const attempt = async (signIn: () => Promise<User>) => {
    setBusy(true);
    setError('');
    try {
      onUser(await signIn());
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  const enterAsGuest = async (profile: object): Promise<User> => {
    guest.set((await api('POST', '/eval/token', profile)).token);
    return (await api('GET', '/me')).user;
  };
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    void attempt(async () => {
      const login = { email: form.get('email'), password: form.get('password') };
      if (mode === 'guest') return enterAsGuest(readProfile(form));
      guest.set(null);
      return (await api('POST', `/auth/${mode}`, mode === 'signup' ? { ...login, profile: readProfile(form) } : login)).user;
    });
  };
  return (
    <main className="welcome">
      <section>
        <p className="brand">Twiggy <b>Genie</b></p>
        <h1>Aaj kya khaoge?</h1>
        <p>Tap a bowl, or just say what you want to eat. Genie finds it, checks your diet and allergies, and orders only after you say yes.</p>
        <Thali bowls={BOWLS} picked={wish} onPick={(key) => {
          onWish(key);
          if (innerWidth <= 860) document.querySelector('.card')?.scrollIntoView({ behavior: 'smooth' }); // the next step is below on a phone
        }}><Food picture="north" /></Thali>
      </section>
      <form onSubmit={submit} className="card" key={mode}>
        <div className="tabs" role="group" aria-label="How to continue">
          {([['guest', 'Try as guest'], ['signup', 'Sign up'], ['login', 'Log in']] as const).map(([m, label]) => (
            <button type="button" key={m} aria-pressed={mode === m} onClick={() => { setMode(m); setError(''); }}>{label}</button>))}
        </div>
        {mode !== 'guest' && (
          <>
            <label className="field">Email<input name="email" type="email" required autoComplete="email" /></label>
            <label className="field">Password<input name="password" type="password" required minLength={8} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
          </>
        )}
        {mode === 'guest' && (
          <fieldset className="starters" disabled={busy}><legend>{craving ? `Who wants ${craving.ask}?` : 'Who is eating?'}</legend>
            {STARTERS.map(({ label, where, ...profile }) => (
              <button type="button" key={label} onClick={() => attempt(() => enterAsGuest(profile))}><i className={`mark ${profile.diet}`} /><b>{label}</b><small>{where}</small></button>))}
          </fieldset>
        )}
        {mode === 'signup' && <ProfileFields />}
        {error && <p className="error" role="alert">{error}</p>}
        {mode === 'guest' ? (
          <details className="own"><summary>Someone else? Set your own diet, allergies and city</summary>
            <div><ProfileFields /><button className="primary" disabled={busy}>{busy ? 'One moment…' : 'Start ordering'}</button></div>
          </details>
        ) : <button className="primary" disabled={busy}>{busy ? 'One moment…' : mode === 'signup' ? 'Create account' : 'Log in'}</button>}
        {mode === 'guest' && <p className="fine">Guest sessions last a day and end when you close this tab.</p>}
      </form>
    </main>
  );
}

export function ProfileDialog({ user, onSave, onClose, onLogout }: {
  user: User; onSave: (u: User) => void; onClose: () => void; onLogout: () => void;
}) {
  const [error, setError] = useState('');
  const [token, setToken] = useState('');
  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    try {
      onSave((await api('PATCH', '/me', readProfile(new FormData(e.currentTarget)))).user);
      onClose();
    } catch (err) { setError((err as Error).message); }
  };
  return (
    <dialog ref={(d) => { if (d && !d.open) d.showModal(); }} onClose={onClose} aria-labelledby="profile-title">
      <form onSubmit={save}>
        <h2 id="profile-title">Your profile</h2>
        <ProfileFields user={user} />
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row"><button className="primary">Save profile</button><button type="button" onClick={onClose}>Close</button>
          <button type="button" className="quiet" onClick={onLogout}>Log out</button></div>
      </form>
      {user.email && (
        <section className="connect">
          <h3>Use Twiggy from another assistant</h3>
          <p>Connect Claude, Cursor or any MCP client to <code>{location.origin}/mcp</code> with a personal token. Making a new token turns off the old one.</p>
          {token ? <><code className="token">{token}</code><p className="fine">Copy it now. It is shown once and works for 30 days.</p></>
            : <button type="button" onClick={() => api('POST', '/me/mcp-token').then((r) => setToken(r.token), (e) => setError(e.message))}>Create token</button>}
        </section>
      )}
    </dialog>
  );
}
