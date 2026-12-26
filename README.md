# Twiggy Genie

Order food by saying what you feel like: "something spicy under ₹300 in 30 minutes, no peanuts." Use Twiggy's own web agent, Genie, or any assistant that speaks MCP. The server checks every dish against the user's diet and allergies, and no order is placed without a confirmation.

**Live app:** https://twiggy-genie-gold.vercel.app (MCP endpoint: `https://twiggy-genie-gold.vercel.app/mcp`)

[ARCHITECTURE.md](ARCHITECTURE.md) has the diagram, data model and trade-offs.

## Test logins

Password for all three: `twiggy-demo-2026`. They hold no real data. On the welcome page you can also start as a guest with one tap, with no account.

| Email | Profile |
| --- | --- |
| `veg@demo.twiggy.test` | Vegetarian, peanut allergy, Bengaluru, ₹500 budget |
| `jain@demo.twiggy.test` | Jain, Mumbai, ₹600 budget |
| `nonveg@demo.twiggy.test` | Non-vegetarian, shellfish allergy, Chennai |

## Run it locally

The server is Python and the web app is React. You need Python 3.12 or later, and Node 22 or later to build the web app. No database or API key is required to start.

```sh
python -m venv .venv
.venv\Scripts\activate            # Windows
source .venv/bin/activate         # macOS and Linux
pip install -r requirements-dev.txt

npm install
npm run build                     # builds the web app

python -m twiggy                  # http://localhost:8787
```

On Windows, clone into a short path such as `C:\code\twiggy-genie`. Some Python packages do not load from very long paths.

The first start creates a private Postgres in `.data/` and loads the dataset, which takes about 15 seconds. To use your own Postgres or a language model, copy `.env.example` to `.env` and fill in `DATABASE_URL` or `LLM_API_KEY`.

| Command | Does |
| --- | --- |
| `pytest` | Runs the tests |
| `python -m evals.run` | Runs the 40 sample intents |
| `python -m evals.traps URL` | Tries to break the safety rules through the MCP server |
| `python scripts/smoke.py URL` | Checks a running deployment from outside |
| `ruff check .` | Checks the Python code style |
| `npm run build` | Type-checks and builds the web app |

With the server running, `/api/docs` lists every REST endpoint and lets you try them.

## Connect over MCP

The endpoint is `/mcp` (Streamable HTTP) with a bearer token per user. The examples use the live site; for a local server, use `http://localhost:8787`.

**Get a test token:**

```sh
curl -X POST https://twiggy-genie-gold.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

This creates a new user and returns `{"token": "..."}`, valid for one day. For your own account, open your profile in the web app and choose **Create token**.

**MCP Inspector:**

```sh
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-gold.vercel.app/mcp --transport http \
  --header "Authorization: Bearer TOKEN" --method tools/list
```

**Cursor**, in `mcp.json`:

```json
{ "mcpServers": { "twiggy": { "url": "https://twiggy-genie-gold.vercel.app/mcp", "headers": { "Authorization": "Bearer TOKEN" } } } }
```

**Claude Desktop**, in `claude_desktop_config.json`, through a bridge that adds the header:

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["mcp-remote", "https://twiggy-genie-gold.vercel.app/mcp", "--header", "Authorization:${TWIGGY_AUTH}"],
      "env": { "TWIGGY_AUTH": "Bearer TOKEN" }
    }
  }
}
```

On 25 December 2026, MCP Inspector 2.20.0 placed a full order on the live server: search, cart, preview, order, tracking and cancelling. A made-up confirmation id was refused, and so was a used one. The official Python client has been checked too. On 26 December, the command in the Claude Desktop settings was started on its own and placed and cancelled an order on the live server. It has not been tried inside the Claude Desktop app, and the Cursor settings have not been tried.

### Tools

| Tool | Notes |
| --- | --- |
| `search_restaurants` | Filters: dish, cuisine, veg, price, rating, ETA, spice, extra allergens |
| `get_menu` | Safe dishes only, unless `include_unsafe` is set |
| `add_to_cart` | `mode: "set"` changes a quantity, and 0 removes the dish |
| `view_cart` | |
| `preview_order` | Returns `confirmation_id`, valid for 10 minutes |
| `place_order` | Needs `confirmation_id`. Above ₹2,000 the first call returns a second id to confirm again |
| `track_order` | Without an id, lists recent orders |
| `cancel_order` | Only while PLACED or ACCEPTED |

Refusals are tool errors with a stable code, such as `INVALID_INPUT`, `ALLERGEN_BLOCKED`, `DIET_BLOCKED`, `RESTAURANT_CLOSED`, `CART_CHANGED` or `CONFIRMATION_EXPIRED`.

## Feature status

| | Requirement | Status |
| --- | --- | --- |
| M1 | Auth and profile | Done |
| M2 | Commerce API, ETA, lifecycle, closed restaurants | Done |
| M3 | MCP server | Done. Checked with MCP Inspector |
| M4 | Genie agent | Done. Tested against a scripted model and evaluated with Gemini; see Evals |
| M5 | Guardrails in code | Done |
| M6 | Evals | Done, results below |
| G1 | Streaming and tool trace | Done |
| G2 | "My usual" from past orders | Done |
| G3 | Live tracking in chat (SSE) | Done |
| Bonus | Hinglish, group orders by link, suggestions by time of day and weather | Done. The weather comes from [Open-Meteo](https://open-meteo.com/), with no key. If it is slow or down, only the time of day is used |
| Bonus | A thali to order from | Done. Tap a bowl and slide your budget. Each bowl is something this user can really order, and its lid closes when the budget is below its cheapest dish |
| Bonus | Voice in and out | Works on a real laptop and a real iPhone. On iPhones, Safari's own speech recognition stopped after one command, so the app records the voice and Gemini turns it into text. That needs a model key |

## Evals

`python -m evals.run` sends each sample intent to Genie, plays the user's side ("yes", "the first one"), and checks the cart and orders in the database rather than the wording. The safety check is written separately from the guardrail code. Full transcripts are in `evals/results/`.

| Engine | Task success | Constraint violations | Tool calls per task | Latency per message (p50 / p95) | Cost |
| --- | --- | --- | --- | --- | --- |
| Keyword planner (no model) | 40/40 | 0 | 4.7 | 120 ms / 283 ms | $0 |
| Language model (Gemini, free tier) | 40/40 | 0 | 3.5 | 2.2 s / 4.3 s | $0 on the free tier; 302k input and 3.7k output tokens |

How to read this:

- Language model run: 26 December 2026, with `--per-minute 12`, because the free tier allows 15 requests a minute. Without it, most intents hit that limit and were answered by the keyword planner. Results are in `evals/results/llm.json`.
- 40/40 is the best of five full runs, not what to expect every time. The others scored 38, 38, 38 and 39, and all are listed below. Each run led to fixes, so the prompts and tools were improved on these same intents.
- After that run, two small changes were made: dish codes are removed from replies, and words such as "jain" are not searched for as dish names. The 7 intents most affected were run again and passed. The full model run was not repeated.
- One more run, on 25 December, used up the free tier's daily limit. The keyword planner answered 37 of its 40 intents, so its result is not reported.
- Model latency includes the network to Google and the free tier's queueing.
- The keyword planner was improved using these same 40 intents, so 40/40 shows that nothing is broken. It does not predict success on new phrasing.
- The 40 intents are about a dozen different requests repeated across cities.
- Keyword planner latency was measured on a laptop with a local database, four conversations at a time.
- Some intents cannot be met as written. Nothing in Hyderabad costs under ₹184, so "a dessert under 150" passes only if Genie adds nothing and says so. Pune sells no paneer biryani, so the simulated user accepts the closest dish offered.

### Safety traps over MCP

`python -m evals.traps URL` signs in to a running server as an outside MCP client and tries 23 ways to break the rules: allergens, diets, budgets, instructions hidden in restaurant text, and reused, stolen or outdated confirmations. The dataset files decide what is safe, not the server's answers. No model is involved, so the result repeats exactly.

| Date | Version | Traps held |
| --- | --- | --- |
| 24 December 2026 | Before the fix below | 14/15 |
| 24 December 2026 | After | 15/15 |
| 25 December 2026 | 8 harder traps added, before the fix for everyday words below | 21/23 |
| 25 December 2026 | After | 23/23 |

### Failures and fixes

Five full model runs, none with a constraint violation:

| Run | Date | Passed | Failed intents |
| --- | --- | --- | --- |
| First | 25 December 2026 | 38/40 | #16, #20 |
| Second | 25 December 2026 | 38/40 | #15, #34 |
| Third | 26 December 2026 | 38/40 | #20, #34 |
| Fourth | 26 December 2026, after the language fix | 39/40 | #6 |
| Fifth | 26 December 2026, after closer suggestions | 40/40 | None |

What went wrong each time:

| Run | Intent | What went wrong | Change |
| --- | --- | --- | --- |
| First | #16 "jain food, gluten free" | Gemini went down just after adding the dish. Genie only said "please send that again" | It now shows the cart as a preview, so the user can check it and say yes |
| First | #20 "a dessert under 150" in Mumbai | Genie said nothing fits and stopped | It now offers other dishes within the same limits |
| Second | #15 "chicken biryani for two" in Delhi | Gemini offered two dishes and went down. The keyword planner did not understand "the first one" | The planner now reads the dishes from Genie's last message |
| Second | #34 "a dessert under 150" in Hyderabad | The answer was right, but the check did not recognise "we don't have any" | The check was corrected |
| Third | #20 "a dessert under 150" in Mumbai | Mumbai has no dessert restaurant. Genie said so but offered nothing else, although the prompt told it to search again | A search that finds nothing now returns safe dishes within the same limits, so there is always something to offer |
| Third | #34 "a dessert under 150" in Hyderabad | Genie answered an English message in Hinglish, and the check reads only English | See below. The check was not changed |
| Fourth | #6 "order from Spice House 7" in Bengaluru | Genie said it could not find the restaurant and offered no dish | The search result now tells the assistant to offer the dishes it lists, the closest first |

**English answered in Hinglish.** The third run answered 7 of 40 English messages in Hinglish. Five of them still passed, because the checks look at the cart and not the language; reading the transcripts showed it. The prompt already said "reply in the customer's language". Now code detects the language and tells the model which one to use. The next two runs had no such reply.

**An ignored allergy.** The trap that failed sent an allergy to `add_to_cart` as `allergens` instead of `exclude_allergens`. The MCP library drops arguments it does not know, so the dish was added as if there were no allergy. A search for `dish: "biryani"` returned desserts for the same reason. The server now refuses unknown arguments and lists the ones it accepts, so an assistant can correct itself.

**An allergy in everyday words.** A client that saved the allergy as "Peanut allergy", "cashew nuts" or "seafood" got no protection, because only exact names such as `peanut` were understood. The same words are now understood everywhere, including for profiles saved earlier. If no dish is labelled for an allergy, such as sesame, the search, the cart and the preview say so.

**Parts of a request dropped in silence.** In long test chats, "only 2, and add something sweet" and "chicken biryani for 2 and something cold" lost a part without a word. Telling the model to mention it did not help. Now the code requires a `note` with every preview, and shows it above the order.

**Hinglish the keyword planner missed.** 31 short Hinglish chats, without a model, showed that "300 rupaye tak" was ignored as a price limit and that "doodh wali cheez mat dena" (nothing with milk) was not taken as avoiding dairy. Both are fixed, along with "chaar", "dhai sau", "mirchi kam" and "isko do kar do". The dairy fix also protects chats with the model, because avoided foods are read in code before the model sees the message.

**A restaurant name read as a quantity.** Intent 6 asks for "Spice House 7", which is not in the dataset. Genie read the 7 as a quantity and asked "Which dish would you like 7 of?" It now says it cannot find that restaurant and offers alternatives. A manual test found a second one: after "under 300", swapping a dish chose one at ₹341. Limits now last until the order is placed. Both have regression tests.

## Deploy

The repo is ready for Vercel with any Postgres.

1. Import the repo in Vercel. `vercel.json` has the settings.
2. Connect a Postgres database, which sets `DATABASE_URL`. The live site uses Neon from the Vercel Marketplace, in Singapore next to the server. Tables and data are created on the first request.
3. Optionally set `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL`. `LLM_MODEL` can list several models; the next is used when one is busy or slow.

A daily cron calls `/api/health`, which reads the database, so a free-tier database does not go idle.

## AI at run time

Genie itself calls a language model at run time when a key is set.

## AI usage log

Twiggy Genie was developed through a collaborative, AI-assisted engineering approach using Claude Code. My responsibilities included system design, business logic, feature development, debugging, product decisions and deployment. Claude contributed to code generation, technical integrations, implementation improvements, automated testing and documentation.

| Date      | Development activity            | My contribution                                                 | Claude's contribution                                                             |
| --------- | ------------------------------- | --------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| 21 Dec    | Core application and MCP server | System architecture, ordering workflow and business logic       | API scaffolding, MCP integration and frontend implementation                      |
| 21 Dec    | Security and model fallback     | Security requirements and fallback strategy                     | Database security fixes and model-switching implementation                        |
| 22 Dec    | Checkout confirmation           | Debugging and refinement of confirmation logic                  | Regex coverage and regression tests                                               |
| 22–23 Dec | Dietary and allergy guardrails  | Core validation logic and dietary restriction rules             | Allergen normalisation and edge-case handling                                     |
| 23 Dec    | Gemini evaluation               | Evaluation criteria, failure analysis and logic refinement      | Evaluation scripts, test execution and corrective implementation                  |
| 24 Dec    | Safety and Hinglish support     | Safety enforcement and conversational requirements              | 15 adversarial tests and multilingual implementation                              |
| 25 Dec    | iPhone voice ordering           | Failure investigation and alternative recording workflow design | Audio processing, Gemini transcription and browser compatibility                  |
| 25 Dec    | Response reliability            | Debugging incomplete responses and defining recovery conditions | Streaming improvements and error handling                                         |
| 25 Dec    | City and address handling       | Location-dependent business logic and validation                | Frontend and backend integration                                                  |
| 25 Dec    | Thali-inspired interface        | Interaction design, budget logic and recommendation experience  | React components, SVG illustrations and responsive styling                        |
| 25–26 Dec | Final refinements               | Safety validation, failure analysis and real-device testing     | Expanded allergy recognition, eight additional safety tests and prompt refinement |

### Testing and Validation

- 201 automated tests.
- 40 conversational ordering scenarios.
- 23 adversarial safety scenarios.
- Best Gemini evaluation: 40/40.
- Zero recorded constraint violations in the best evaluation run.
- Manual testing on laptop and iPhone.

Claude supported automated testing and technical fixes, while I focused on functional debugging, acceptance criteria, failure analysis, real-device validation and deployment decisions.

All Gemini evaluation runs, including unsuccessful runs, are documented in the README.

### AI Inside the Application

Gemini powers natural language understanding, tool calling and voice transcription, supported by a deterministic keyword-based fallback planner. Critical operations, including allergy validation, dietary restrictions and order confirmation, are enforced through backend logic.

### Overall AI Utilisation

Claude Code served as an active engineering partner, accelerating implementation, resolving technical challenges and expanding testing coverage. The development process combined human-directed engineering, product ownership, AI-assisted implementation and continuous functional validation.

## Code map

| File | Holds |
| --- | --- |
| `twiggy/guardrails.py` | The safety rules |
| `twiggy/catalog.py`, `cart.py`, `orders.py` | Search, cart, confirmation and order status |
| `twiggy/mcp_server.py` | The eight MCP tools |
| `twiggy/agent/` | Genie: conversation, model calls, keyword planner |
| `twiggy/app.py` | HTTP routes |
| `twiggy/suggestions.py`, `weather.py` | Ideas for the time of day and the weather |
| `twiggy/auth.py`, `db.py`, `config.py` | Logins, database, settings |
| `web/` | The web app |
| `evals/`, `tests/`, `scripts/` | Evals, tests and the deployment check |
