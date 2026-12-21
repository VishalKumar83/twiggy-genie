import { normaliseAllergens, type Diet, type User } from '../profile.js';

/** English and Hinglish replies that mean yes and nothing else. "Yes but make it two" must not match. */
const YES = /^(yes|y|yep|yeah|yup|sure|ok|okay|confirm|confirmed|go ahead|do it|place it|place (the|my) order|order it|haan?|haan? ji|ji|ji haan?|theek hai|thik hai|kar do|order kar do|mangwa do)$/;
const NO = /^(no|n|nope|nah|don'?t|stop|cancel|cancel it|not now|leave it|nahi|nahin|mat karo|rehne do)$/;
const FILLER = /\b(please|pls|thanks|thank you|genie|bhai|yaar)\b/g;
const tidy = (s: string) => s.toLowerCase().replace(FILLER, ' ').replace(/[^a-z' ]+/g, ' ').replace(/\s+/g, ' ').trim();

export function isYes(message: string) {
  if (/\d/.test(message)) return false;
  const t = tidy(message);
  // "haan kar do", "yes place the order": every part must itself be a yes.
  return YES.test(t) || (/^(yes|haan?|ok|okay|sure) /.test(t) && YES.test(t.replace(/^\S+ /, '')));
}
export const isNo = (message: string) => NO.test(tidy(message));

const AVOIDABLE = 'peanuts?|groundnuts?|moongphali|mungfali|tree nuts?|nuts?|cashews?|almonds?|walnuts?|pistachios?|dairy|milk|lactose|gluten|wheat|maida|soya?|eggs?|anda|shellfish|prawns?|shrimps?|crabs?|fish';
const LIST = `((?:${AVOIDABLE})(?:(?:\\s*,\\s*(?:and\\s+|or\\s+)?|\\s+(?:and|or|aur|ya)\\s+)(?:${AVOIDABLE}))*)`;
const AVOID = [
  new RegExp(`\\b(?:no|without|avoid|allergic to|allergy to|bina|minus)\\s+(?:any\\s+)?${LIST}\\b`, 'g'),
  new RegExp(`\\b${LIST}[\\s-]*(?:free|allergy|se allergy|nahi|mat)\\b`, 'g'),
];

/** Allergens the user rules out in their own words. Kept for the rest of the conversation. */
export function statedAllergens(message: string): string[] {
  const t = message.toLowerCase();
  const found = AVOID.flatMap((re) => [...t.matchAll(re)].flatMap((m) => m[1]!.match(new RegExp(AVOIDABLE, 'g')) ?? []));
  return normaliseAllergens(found);
}

export function statedDiet(message: string): Diet | null {
  const t = message.toLowerCase();
  if (/\bjain\b/.test(t)) return 'jain';
  if (/\b(pure veg|shakahari)\b/.test(t) || /(?<!non[\s-]?)\bvegetarian\b/.test(t)) return 'veg';
  return null;
}

const STRICTNESS: Record<Diet, number> = { nonveg: 0, eggetarian: 1, veg: 2, jain: 3 };

export interface Stated { allergens: string[]; diet: Diet | null }

/** The profile plus what was said in chat. Chat can make the rules stricter, never looser. */
export const effectiveUser = (user: User, stated: Stated): User => ({
  ...user,
  allergens: [...new Set([...user.allergens, ...stated.allergens])],
  diet: stated.diet && STRICTNESS[stated.diet] > STRICTNESS[user.diet] ? stated.diet : user.diet,
});
