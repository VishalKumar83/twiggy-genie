const num = (name: string, fallback: number) => {
  const v = Number(process.env[name]);
  return process.env[name] && Number.isFinite(v) ? v : fallback;
};

export const config = {
  port: num('PORT', 8787),
  databaseUrl: process.env.DATABASE_URL ?? '',
  /** Set to the provider's CA certificate (PEM) to verify the database server's identity. */
  databaseCa: process.env.DATABASE_CA_CERT ?? '',
  /** Where the embedded Postgres keeps its files when DATABASE_URL is not set. */
  pgliteDir: process.env.PGLITE_DIR ?? '.data/pg',
  confirmationTtlMs: num('CONFIRMATION_TTL_SECONDS', 600) * 1000,
  /** Orders above this total (rupees) need a second, separate confirmation. */
  highValueLimit: 2000,
  /** Multiplies simulator speed. 1 = delivered four minutes after placing. */
  simSpeed: num('SIM_SPEED', 1),
  llm: {
    /** `llm_key` is the name used on the live Vercel project, where a sensitive variable cannot be renamed. */
    apiKey: (process.env.LLM_API_KEY || process.env.llm_key || '').trim(),
    baseUrl: (process.env.LLM_BASE_URL ?? 'https://generativelanguage.googleapis.com/v1beta/openai').replace(/\/$/, ''),
    /** Tried in order. The next one is used when a model is busy, missing or too slow. */
    models: (process.env.LLM_MODEL || 'gemini-3.5-flash-lite,gemini-helium,gemini-3.8-flash').split(',').map((m) => m.trim()).filter(Boolean),
    reasoningEffort: process.env.LLM_REASONING_EFFORT ?? 'low',
    /** How long a model may take to start answering. */
    startTimeoutMs: num('LLM_START_TIMEOUT_SECONDS', 12) * 1000,
    /** USD per million tokens; used only to report cost. */
    inputPrice: num('LLM_INPUT_USD_PER_M', 0),
    outputPrice: num('LLM_OUTPUT_USD_PER_M', 0),
  },
};

/** Replaceable clock, so tests can expire confirmations and advance orders. */
export const clock = { now: () => Date.now() };
