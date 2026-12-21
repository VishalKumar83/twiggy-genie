import { clock } from './config.js';
import type { Db } from './db.js';
import { usualOrder } from './orders.js';
import type { User } from './profile.js';

/** Ideas for the current time in India, led by the user's usual order if they have one. */
export async function suggestions(db: Db, user: User) {
  const hour = Number(new Intl.DateTimeFormat('en-GB', { hour: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Kolkata' }).format(clock.now()));
  const [greeting, ideas] =
    hour >= 5 && hour < 11 ? ['Good morning', ['idli sambar for breakfast', 'a masala dosa']]
    : hour >= 11 && hour < 16 ? ['Good afternoon', ['a light healthy lunch', 'something spicy under 300']]
    : hour >= 16 && hour < 19 ? ['Good evening', ['street food for a snack', 'pani puri under 150']]
    : hour >= 19 && hour < 23 ? ['Good evening', ['biryani for two', 'a north indian dinner under 350']]
    : ['Up late?', ['a dessert under 150', 'something quick in 30 minutes']];
  const usual = await usualOrder(db, user);
  return {
    greeting, usual,
    prompts: [...(usual ? [`My usual from ${usual.restaurant_name}`] : []), ...ideas, 'Kuch meetha mangwa do'].slice(0, 4),
  };
}
