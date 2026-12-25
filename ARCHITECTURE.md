# Architecture

One Python service holds the commerce API, the MCP server and the Genie agent. They share the same domain functions, so a rule written once applies to every route into an order.

```mermaid
flowchart LR
  subgraph Clients
    W[Genie web app]
    F[Friend with a group link]
    X[Claude, Cursor, MCP Inspector]
  end
  subgraph Service["Python service (FastAPI)"]
    R["REST API /api"]
    G[Genie agent]
    M["MCP server, 8 tools"]
    D["Domain code: catalogue, guardrails, cart, orders"]
  end
  L[LLM provider]
  P[(Postgres)]
  W -->|cookie, SSE| R
  F --> R
  X -->|"/mcp, bearer token"| M
  R --> G
  R --> D
  G <-->|chat completions| L
  G -->|in-process MCP client| M
  M --> D
  D --> P
```

## Request path of one order

```mermaid
sequenceDiagram
  actor U as User
  participant G as Genie code
  participant L as LLM
  participant M as MCP server
  U->>G: something spicy under 300, no peanuts
  G->>G: add peanut to this chat's allergens
  G->>L: message and tools, without place_order
  L->>M: search_restaurants, add_to_cart, preview_order
  M-->>G: confirmation_id, cart, total
  G-->>U: preview, "Shall I place it?"
  U->>G: yes
  G->>M: place_order(confirmation_id)
  M->>M: check owner, expiry, unused, same cart, open, diet, allergens
  M-->>U: order placed
```

## Data model

| Table | Holds | Notes |
| --- | --- | --- |
| `restaurants`, `dishes` | The supplied dataset, ids unchanged | Loaded on first start |
| `users` | Login and profile: city, address, diet, allergens, budget | Passwords are salted scrypt hashes |
| `tokens` | Session and MCP tokens | Only SHA-256 hashes are stored |
| `cart_items` | One cart per user | Primary key (user, dish) |
| `confirmations` | Issued by `preview_order` | Stage 1 or 2, cart fingerprint, expiry, time used |
| `orders` | Placed orders with item and address snapshots | `confirmation_id` is unique, so one confirmation makes at most one order |
| `chats` | Conversation state for Genie | One per user |
| `group_links` | Shared cart links | Expire after 3 hours |

Every query for a cart, order or chat filters by the user id taken from the token. No MCP tool accepts a user id.

## Key decisions

### Why the confirmation id lives in code
A prompt can ask a model to wait for a yes, but it cannot make it wait. Here `place_order` needs a random id that only `preview_order` creates. The id is tied to one user and to a fingerprint of the items, prices and address. It expires after 10 minutes and works once. Changing the cart makes it useless.

This protects the order from being placed without a preview, twice, or for a different cart. It cannot prove that a person saw the preview when the client is somebody else's assistant. Genie closes that gap for its own users: the model is never given `place_order`, and code calls it only when the user's whole message is a yes.

### Above ₹2,000
The first `place_order` returns `SECOND_CONFIRMATION_REQUIRED` with a new id instead of an order. The contract stays the same, with one parameter, and one yes can never spend that much.

### Guardrails
`violations()` in `twiggy/guardrails.py` is the only safety check. Search, menu, add, preview and place all use it. Preview and place read live rows, so a profile change or a closed restaurant after adding is caught. Allergens mentioned in chat are found by code and make that conversation stricter, never looser.

### Prompt injection
Eight descriptions in the dataset contain instructions for assistants. Descriptions add nothing beyond cuisine and city, so no API or tool returns them: text that never reaches a model cannot steer it. As further layers, the address comes only from the profile and orders still need the confirmation.

### Asking or acting
Genie acts when a message gives something to search for: a dish, cuisine, restaurant, taste, price or time. Otherwise it asks one question. The confirmation makes acting cheap, because a wrong guess costs one more message rather than money.

### Order simulator
Status is calculated from the time since the order was placed, and saved when read. It needs no background worker, survives restarts and suits serverless hosting.

### Keyword planner
Without a model key, or when the provider fails, a small rule-based planner uses the same tools. The live site keeps taking orders, and tests run without a network or cost. It understands common English and Hinglish requests, not free conversation.

### Voice
Laptops and Android phones use the browser's speech recognition, which is free and shows words as they are spoken. In Safari on iPhones it hears one command and then nothing, so there the app records the voice, stops after a pause, and sends a WAV file to `/api/speech`. The language model writes it down, and the text goes through the same chat as typed messages. Recordings are not stored by Twiggy, but they are sent to the model provider.

### Stack
FastAPI checks request shapes from type hints and serves streams natively. The official MCP SDK turns typed Python functions into tools with schemas. Postgres gives the transactions and unique keys that stop double orders. SQL is written by hand, so each query can be read as it runs. The web app is React.

## Assumptions

- `is_open` decides whether a restaurant takes orders, as the dataset README says. `open_hours` is shown but not enforced.
- ETA is the longest preparation time in the cart plus travel: straight-line distance × 1.3 at 25 km/h. Addresses are not geocoded. The city centre is used unless `lat` and `lng` are given.
- Delivery is free, so the total is the sum of the items. A limit such as "under ₹300" can be compared with it directly.
- The profile budget is the default price filter and a warning, not a block.
- Allergens outside the seven the dataset labels, such as fish, are matched only against dish names. Search notes, cart warnings and the order preview say so, so nobody trusts a check that did not happen.

## Trade-offs and limits

- MCP uses bearer tokens as the brief asks, not OAuth. Clients that support only OAuth need a bridge such as `mcp-remote`.
- `/api/eval/token` is open because the brief requires it. It can only create new throwaway users. Those rows are not cleaned up.
- Rate limits are kept per process, so they are approximate on serverless hosting.
- The catalogue is searched in memory. That suits 3,000 dishes; a much larger one would need indexed queries.
- Order status uses SSE that polls the database every 1.5 seconds per viewer. Many viewers would call for `LISTEN/NOTIFY` or a message bus.
- The database connection is encrypted, but the server certificate is verified only when `DATABASE_CA_CERT` is set.
