import { createApp } from '../src/app.js';
import { openDb, type Db } from '../src/db.js';
import { ensureDemoUsers } from '../src/demo.js';

let db: Promise<Db> | undefined;
/** One connection pool per warm function instance. A failed start is retried on the next request. */
export default createApp(() => (db ??= openDb().then(ensureDemoUsers).catch((e) => { db = undefined; throw e; })));
