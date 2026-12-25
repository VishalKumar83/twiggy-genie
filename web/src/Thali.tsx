import { useState, type ReactNode } from 'react';

/** One bowl of the thali: a kind of food this user can order, and its lowest price. */
export interface Bowl { key: string; label: string; ask: string; from: number }

const dots = (at: number[][], r: number, fill: string) => at.map(([x, y], i) => <circle key={`${fill}${i}`} cx={x} cy={y} r={r} fill={fill} />);
const RING = [[50, 24], [73, 37], [73, 63], [50, 76], [27, 63], [27, 37]];
const chilli = (x: number, y: number, turn: number) => <path key={`${x}${y}`} transform={`translate(${x} ${y}) rotate(${turn})`} d="M-14 0Q0 -10 15 3Q0 0 -14 0z" fill="#2c7a3f" />;

const leaf = (x: number, y: number, turn: number) => <path key={`l${x}${y}`} transform={`translate(${x} ${y}) rotate(${turn})`} d="M0 6Q-9 3 -6 -3Q-4 -8 0 -5Q4 -8 6 -3Q9 3 0 6zM0 5V11" fill="#3d9a2b" stroke="#2c7a1f" strokeWidth="1" />;
const chunk = (x: number, y: number, turn: number, top: string, side: string) => (
  <g key={`c${x}${y}`} transform={`translate(${x} ${y}) rotate(${turn})`}><path d="M-13 -4Q-11 -13 2 -12Q14 -11 14 0Q13 12 0 12Q-14 11 -13 -4z" fill={side} /><path d="M-11 -5Q-9 -12 2 -11Q12 -10 11 -2Q9 6 -1 6Q-12 5 -11 -5z" fill={top} /></g>);
const RICE = Array.from({ length: 70 }, (_, i) => {
  const out = 45 * Math.sqrt((i + 0.5) / 70);
  const x = 50 + out * Math.cos(i * 2.4), y = 50 + out * Math.sin(i * 2.4), turn = i * 1.9;
  return <path key={`r${i}`} d={`M${x} ${y}l${7 * Math.cos(turn)} ${7 * Math.sin(turn)}`} stroke={i % 4 ? '#fff1c9' : '#ff9d1c'} strokeWidth="3.4" strokeLinecap="round" />;
});

/** Food seen from above, drawn on a 100 by 100 circle. */
const FOOD: Record<string, [string, ReactNode]> = {
  spicy: ['#c9270c', <><path d="M6 60Q30 82 58 78T94 48" stroke="#ff7a1a" strokeWidth="9" fill="none" />{chunk(34, 36, -15, '#e8641c', '#8a2508')}{chunk(66, 40, 25, '#f07a22', '#8a2508')}{chunk(46, 66, 70, '#e8641c', '#8a2508')}<path d="M22 54Q40 48 54 53T84 62" stroke="#ffe9c4" strokeWidth="3.5" fill="none" strokeLinecap="round" />{leaf(52, 26, 20)}{leaf(74, 68, -40)}{leaf(26, 72, 60)}</>],
  sweet: ['#f2a01e', <>{dots([[36, 38], [65, 44], [44, 68]], 17, '#8c3510')}{dots([[31, 32], [60, 38], [39, 62]], 4, '#c77b45')}{dots([[52, 26], [72, 66], [24, 56]], 2.5, '#4f9a4a')}</>],
  biryani: ['#eb9c12', <><g>{RICE}</g>{chunk(36, 40, 10, '#d9611a', '#7d2a0a')}{chunk(66, 60, 60, '#d9611a', '#7d2a0a')}<path d="M58 24q12 0 14 10M28 66q4 12 16 12" stroke="#8a3a10" strokeWidth="4" fill="none" strokeLinecap="round" />{leaf(58, 38, 15)}{leaf(42, 66, -30)}{leaf(78, 40, 70)}</>],
  mild: ['#fdbd1f', <><path d="M22 44Q34 24 56 30T78 58Q66 78 44 72" stroke="#ffdc73" strokeWidth="9" fill="none" strokeLinecap="round" /><path d="M36 56q10 -12 24 -6M54 62q8 2 12 -4" stroke="#c9270c" strokeWidth="4.5" fill="none" strokeLinecap="round" />{dots([[34, 38], [46, 44], [66, 40], [42, 66], [62, 72], [28, 58]], 2, '#6b3208')}{leaf(56, 40, 10)}{leaf(36, 70, -50)}{leaf(72, 62, 60)}</>],
  street: ['#a8481a', <>{dots(RING, 13, '#f3b44f')}{dots(RING, 6, '#6b8f2a')}{dots([[50, 50]], 12, '#8f1a10')}</>],
  dosa: ['#3f8a35', <><path d="M8 62L82 22Q94 30 90 42L18 80Q6 76 8 62z" fill="#eb9a26" /><path d="M14 66L84 28M18 74L88 37" stroke="#a85c14" strokeWidth="3" />{dots([[30, 30]], 13, '#fff3d6')}{dots([[70, 74]], 13, '#d63a12')}</>],
  healthy: ['#4fa02f', <>{dots([[32, 36], [66, 64]], 12, '#d6362b')}{dots([[62, 32], [36, 68]], 12, '#cfe8a8')}{dots([[62, 32], [36, 68]], 7, '#eef7d8')}{dots([[50, 50], [80, 46], [20, 54]], 5, '#f0a030')}</>],
  paneer: ['#ec6a0c', <><path d="M8 40Q34 20 58 34T94 36" stroke="#ff9a2e" strokeWidth="8" fill="none" />{[[24, 26, 12], [54, 22, -8], [32, 56, -14], [62, 52, 18]].map(([x, y, t]) => <g key={`${x}${y}`} transform={`rotate(${t} ${x} ${y})`}><rect x={x} y={y} width="21" height="22" rx="4" fill="#e8b865" /><rect x={x} y={y} width="21" height="18" rx="4" fill="#fff3d4" /></g>)}{leaf(50, 50, 10)}{leaf(26, 52, -40)}{leaf(80, 78, 50)}</>],
  pizza: ['#c98436', <>{dots([[50, 50]], 40, '#ffc934')}{dots(RING, 7, '#c22a14')}{dots([[50, 50], [40, 34], [62, 70]], 4, '#2c7a3f')}<path d="M50 8V92M12 30L88 70M12 70L88 30" stroke="#c98436" strokeWidth="2" /></>],
  chinese: ['#a8480f', <><g stroke="#ffcf5e" strokeWidth="5" fill="none"><path d="M10 36Q30 16 50 36T92 34M8 52Q30 32 50 52T94 50M10 68Q30 48 50 68T92 66M22 84Q40 66 60 84" /></g>{dots([[34, 44], [70, 58]], 5, '#2c7a3f')}{dots([[58, 34], [40, 74]], 5, '#d6362b')}</>],
  south: ['#e2600f', <>{dots([[37, 38], [64, 56]], 22, '#fffaf0')}{dots([[37, 38], [64, 56]], 15, '#f1eadb')}{dots([[34, 74], [70, 24]], 4, '#2c7a3f')}</>],
  north: ['#a8551a', <>{[[40, 42, 30], [58, 58, 30]].map(([x, y, r]) => <g key={x}><circle cx={x} cy={y} r={r} fill="#c97a22" /><circle cx={x} cy={y! - 2} r={r! - 3} fill="#f7b649" />{dots([[x! - 11, y! - 9], [x! + 8, y! - 12], [x! + 12, y! + 5], [x! - 5, y! + 9]], 4, '#d98a2a')}</g>)}<path d="M50 48Q58 40 68 46" stroke="#fff0b8" strokeWidth="5" fill="none" strokeLinecap="round" /></>],
};

/** Picks a drawing for a dish from its name. */
const NAMES: [RegExp, string][] = [
  [/dosa|uttapam/i, 'dosa'], [/biryani|rice|pulao|khichdi/i, 'biryani'], [/idli|vada(?! pav)|sambar|upma/i, 'south'], [/pizza|pasta/i, 'pizza'],
  [/salad|bowl|sprout/i, 'healthy'], [/noodle|manchurian|kung pao/i, 'chinese'], [/paneer/i, 'paneer'], [/puri|chaat|pav|dabeli/i, 'street'],
  [/custard|malai|jamun|brownie|chikki/i, 'sweet'], [/paratha|bhature|thali|roll|naan/i, 'north'], [/dal /i, 'mild'],
  [/chicken|mutton|josh|crab|prawn|fish/i, 'spicy'],
];
export const pictureOf = (name: string, spice = 0) => NAMES.find(([words]) => words.test(name))?.[1] ?? (spice >= 3 ? 'spicy' : 'mild');

export function Food({ picture }: { picture: string }) {
  const [sauce, bits] = FOOD[picture] ?? FOOD.mild!;
  return <svg className="food" viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="50" fill={sauce} />{bits}</svg>;
}

const COLD = new Set(['sweet', 'healthy']); // no steam from these

/** Bowls sit in a ring on the plate. */
const place = (i: number, of: number) => {
  const angle = (i / of) * 2 * Math.PI - Math.PI / 2;
  return { left: `${50 + 32 * Math.cos(angle)}%`, top: `${48.5 + 32 * Math.sin(angle)}%`, '--i': i } as React.CSSProperties;
};

export function Thali({ bowls, picked, limit = Infinity, onPick, children }: {
  bowls: Omit<Bowl, 'ask'>[]; picked?: string; limit?: number; onPick: (key: string) => void; children?: ReactNode;
}) {
  return (
    <div className="thali" role="group" aria-label="Pick a bowl">
      {bowls.map((b, i) => {
        const closed = b.from > limit;
        return (
          <button type="button" key={b.key} className="bowl" style={place(i, bowls.length)} data-closed={closed} aria-pressed={picked === b.key} onClick={() => onPick(b.key)}>
            <span className="pot"><Food picture={b.key} /><i className="lid" />{picked === b.key && !closed && !COLD.has(b.key) && <span className="steam"><i /><i /><i /></span>}</span>
            <span className="name">{closed ? `from ₹${b.from}` : b.label}</span>
            {closed && <span className="hidden">{b.label}</span>}
          </button>);
      })}
      <div className="middle">{children}</div>
    </div>
  );
}

/** Pick a bowl and a price. Lids close over the bowls that cost more. */
export function ThaliPicker({ bowls, budget, onAsk }: { bowls: Bowl[]; budget: number | null; onAsk: (text: string) => void }) {
  const most = budget ?? 800;
  const [limit, setLimit] = useState(Math.min(most, 300));
  const [picked, setPicked] = useState(bowls[0]!.key);
  const bowl = bowls.find((b) => b.key === picked)!;
  const anyPrice = budget === null && limit >= most;
  const pick = (key: string) => {
    setPicked(key);
    setLimit((l) => Math.max(l, bowls.find((b) => b.key === key)!.from)); // tapping a closed bowl raises the price to open it
  };
  const words = anyPrice ? bowl.ask : `${bowl.ask} under ₹${limit}`;
  const closed = bowl.from > limit;
  return (
    <div className="picker">
      <Thali bowls={bowls} picked={picked} limit={limit} onPick={pick}>
        <output className="price">{anyPrice ? 'Any' : `₹${limit}`}</output><span>{anyPrice ? 'price' : 'or less'}</span>
      </Thali>
      <label className="budget"><span>Slide your budget</span>
        <input type="range" min={Math.min(50, most)} max={most} value={limit} onChange={(e) => setLimit(Number(e.target.value))}
          style={{ '--at': `${((limit - Math.min(50, most)) / Math.max(1, most - Math.min(50, most))) * 100}%` } as React.CSSProperties}
          aria-valuetext={anyPrice ? 'Any price' : `₹${limit} or less`} />
      </label>
      <button className="primary ask" disabled={closed} onClick={() => onAsk(words[0]!.toUpperCase() + words.slice(1))}>
        {closed ? `${bowl.label} starts at ₹${bowl.from}` : `Ask for ${words}`}
      </button>
    </div>
  );
}
