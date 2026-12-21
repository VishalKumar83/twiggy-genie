import { createApp } from './app.js';
import { config } from './config.js';
import { openDb } from './db.js';
import { ensureDemoUsers } from './demo.js';

const db = openDb().then(ensureDemoUsers);
await db;
createApp(() => db).listen(config.port, () => console.log(`Twiggy is running at http://localhost:${config.port}`));
