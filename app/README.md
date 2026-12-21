# Full-Stack App — Variant PDP

A small product detail page backed by a FastAPI service and a React/TypeScript client.
The exercise is about observable end-to-end behaviour, correctness and clear engineering
decisions — not visual polish, authentication or checkout.

---

## 1. What is included

- **Product**: `Aeris Everyday Tee`, two option dimensions (`colour`, `size`).
- **Catalogue**: 11 seeded SKUs out of 12 theoretical combinations.
  - `Sage / L` has **no SKU** — an impossible combination, disabled in the UI.
  - `Graphite / L` has **zero stock** — a selectable out-of-stock SKU.
  - `Sand / M` has **one unit** — used by the stock-race tests.
- Each SKU has its own ID, code, option values, price (integer minor units), available
  quantity and a local SVG image. No credentials or real customer data are included.

---

## 2. Setup

Python 3.11+ and Node 18+ are required.

**All commands below assume the repository root as the working directory** (the directory
containing `app/`, `A/`, `B/` and `C/`). If you are inside `app/frontend`, run `cd ../..` first —
`app/requirements.txt` does not exist relative to that directory.

Homebrew Python (and many Linux distributions) mark the system interpreter as *externally
managed* per [PEP 668](https://peps.python.org/pep-0668/), so installing packages globally with
`pip install` is rejected. Use a virtual environment; it is ignored by `.gitignore`.

```bash
# From the repository root
python3 -m venv .venv
source .venv/bin/activate          # macOS/Linux; Windows: .venv\Scripts\activate
python -m pip install -r app/requirements.txt

# Frontend dependencies (npm has no Python venv requirement)
cd app/frontend && npm install && cd ../..
```

The `python` executable above is the one inside the activated venv. If you start a new shell,
re-run `source .venv/bin/activate` before any Python command below. Do not use
`--break-system-packages`; it can damage the Homebrew Python installation.

### Run both services

Two terminals are needed (no container or single-command launcher is provided):

```bash
# Terminal 1 — API at http://127.0.0.1:8000
cd "Aeris Health" && source .venv/bin/activate
python app/run.py

# Terminal 2 — UI at http://127.0.0.1:5173
cd "Aeris Health/app/frontend" && npm run dev
```

The Vite dev server proxies `/api` and `/healthz` to the API, so the browser sees one origin.
Optional backend environment variables: `HOST` (default `127.0.0.1`), `PORT` (default `8000`).

---

## 3. Commands

```bash
# Backend: service + API tests (from repository root, venv activated)
python -m unittest app.tests.test_service app.tests.test_web -v

# Backend + all other modules
python run_tests.py

# Frontend: type check and production build
cd app/frontend && npm run build

# Frontend: unit/component tests (Node test runner, jsdom, tsx loader)
cd app/frontend && npm test

# Frontend: watch mode
cd app/frontend && npm run test:watch
```

FastAPI's generated OpenAPI page is available at `http://127.0.0.1:8000/docs`; it supplements,
but does not replace, the contract below.

---

## 4. Assumptions

- Prices are integer **minor units** (cents); the UI formats them with `Intl.NumberFormat`.
- Storage is in-memory and seeded on startup. Restarting the API resets stock and the cart.
- The cart is a single shared cart — there is no user or session concept (out of scope).
- An `Idempotency-Key` is required on every add-to-cart call and is bound to the exact
  `(skuId, quantity)` pair for the lifetime of the process.
- CORS allows only the Vite dev origins. This is a development configuration.

---

## 5. Architecture

```
app/
├── run.py                    # uvicorn entry point
├── requirements.txt
├── src/pdp/
│   ├── errors.py             # stable error codes + JSON envelope
│   ├── models.py             # domain types and input validation
│   ├── catalog.py            # seeded product / SKUs
│   ├── service.py            # stock, cart, idempotency (thread-safe)
│   └── web.py                # FastAPI routes, error mapping, CORS
├── tests/
│   ├── test_service.py       # business rules, idempotency, clear cart, stock race
│   └── test_web.py           # HTTP contract via TestClient (incl. DELETE /api/cart)
└── frontend/
    ├── src/api.ts            # only module that knows HTTP
    ├── src/analytics.ts      # typed, transport-agnostic event emitter
    ├── src/domain.ts         # pure SKU resolution / quantity clamping
    ├── src/components/       # presentational React components
    ├── src/App.tsx           # orchestration and UI state
    └── src/__tests__/        # domain/component/styles tests (Node test runner + tsx)
```

Dependencies flow one way: UI → API client → HTTP → service → domain models. The service
never imports FastAPI; the domain module never imports React. This keeps the important
rules testable without a server or a browser.

### Preventing overselling

`PdpService` guards all mutable state with a single `threading.RLock`. The stock check and
the decrement are in **one critical section**, so two concurrent requests for the final
unit cannot both observe it as available: one succeeds (201) and the other sees
`409 E_INSUFFICIENT_STOCK`. Tests exercise this with 20 real threads in the service layer
and 12 concurrent HTTP requests through `TestClient`.

For a multi-process deployment the lock is not sufficient; replace it with a conditional
atomic update in a database, for example:

```sql
UPDATE sku SET available_quantity = available_quantity - :qty
WHERE id = :sku_id AND available_quantity >= :qty;
-- commit only when rowcount == 1, otherwise return 409
```

---

## 6. API contract

All errors use one envelope:

```json
{ "error": { "code": "E_VALIDATION", "message": "...", "details": {} } }
```

`details` is optional. Unexpected failures return `E_INTERNAL` with a generic message;
internal exception text is logged server-side only.

### `GET /api/products/{id}`

Success `200` (the `skus` array is abridged to its first item; all 11 SKUs are returned):

```json
{
  "id": "aeris-tee-001",
  "name": "Aeris Everyday Tee",
  "description": "A mid-weight everyday tee in three washed colours. Choose a colour and size to see its price and availability.",
  "currency": "USD",
  "options": [
    { "id": "colour", "name": "Colour",
      "values": [{ "value": "graphite", "label": "Graphite" }, { "value": "sand", "label": "Sand" }, { "value": "sage", "label": "Sage" }] },
    { "id": "size", "name": "Size",
      "values": [{ "value": "xs", "label": "XS" }, { "value": "s", "label": "S" }, { "value": "m", "label": "M" }, { "value": "l", "label": "L" }] }
  ],
  "skus": [
    {
      "id": "graphite-xs", "sku": "AES-TE-GR-XS", "name": "Graphite / XS",
      "optionValues": { "colour": "graphite", "size": "xs" },
      "priceMinor": 3900, "availableQuantity": 4,
      "image": "/images/tee-graphite.svg"
    }
    /* ... 10 more SKUs ... */
  ]
}
```

`availableQuantity` is always the **current** value, not a cached snapshot.

Failure: `404 E_PRODUCT_NOT_FOUND`.

### `POST /api/cart/items`

Headers: `Content-Type: application/json`, `Idempotency-Key: <client-generated string, 1–128 chars>`.

Request:

```json
{ "skuId": "graphite-xs", "quantity": 2 }
```

Success `201` (new reservation):

```json
{
  "item": { "skuId": "graphite-xs", "quantity": 2, "unitPriceMinor": 3900,
            "lineTotalMinor": 7800, "name": "Graphite / XS", "image": "/images/tee-graphite.svg" },
  "cart": { "items": [ /* ... */ ], "totalItemCount": 2, "subtotalMinor": 7800 },
  "remainingStock": 2,
  "quantityAdded": 2,
  "replayed": false
}
```

A repeat of the same key with the same body returns `200` with `replayed: true` and the
**original** response; stock and cart are unchanged. Reusing the key with a different body
returns `409 E_IDEMPOTENCY_CONFLICT`.

| Status | Code | When |
|---|---|---|
| 400 | `E_VALIDATION` | Missing/invalid `skuId`, `quantity` outside 1–99, missing/long key, unknown JSON fields (e.g. a client-supplied `priceMinor`) |
| 404 | `E_SKU_NOT_FOUND` | SKU does not exist (e.g. the impossible `sage-l`) |
| 409 | `E_INSUFFICIENT_STOCK` | Requested quantity exceeds current stock; `details` includes `available` |
| 409 | `E_IDEMPOTENCY_CONFLICT` | Key reused with a different request body |
| 500 | `E_INTERNAL` | Unexpected failure |

The server derives price and stock from its own catalogue; client-supplied price or stock
fields are rejected rather than trusted.

### `GET /api/cart`

Success `200`:

```json
{
  "items": [{ "skuId": "graphite-xs", "quantity": 2, "unitPriceMinor": 3900,
              "lineTotalMinor": 7800, "name": "Graphite / XS", "image": "/images/tee-graphite.svg" }],
  "totalItemCount": 2,
  "subtotalMinor": 7800
}
```

### `DELETE /api/cart`

No request body. Empties the cart and returns every reserved unit to stock atomically.
Success `200`:

```json
{
  "cart": { "items": [], "totalItemCount": 0, "subtotalMinor": 0 },
  "restoredItemCount": 3
}
```

Repeating the call is safe: an already-empty cart returns `restoredItemCount: 0`. Used
idempotency keys are deliberately **not** removed, so replaying an old add request after a
clear returns the cached response without re-reserving stock. The server remains the source
of truth: the UI re-fetches product and cart after a clear.

| Status | Code | When |
|---|---|---|
| 200 | — | Cart cleared (or already empty) |
| 500 | `E_INTERNAL` | Unexpected failure |

`GET /healthz` returns `{"status":"ok"}`.

---

## 7. Frontend behaviour and states

- **Loading / retryable error**: an initial `role="status"` panel, then a `role="alert"`
  panel with a Retry button if the product request fails.
- **Incomplete selection** / **impossible combination** / **out-of-stock SKU**: distinct
  messages; impossible option values are disabled with `aria-label` explaining why.
- **Quantity input**: a text field with `inputMode="numeric"` accepts keyboard digits only.
  Non-digits are stripped and reported via `role="alert"`; a value above the selected SKU's
  stock turns the field red, announces `Maximum N available` and is replaced with `N`.
  All such warnings auto-dismiss after 2 seconds while the clamped value stays visible.
  Below 1 it becomes 1; an empty field restores the last valid value on blur.
- **Add to cart**: `aria-busy` while in progress; the button is disabled and a ref guard
  prevents a second submission; success is announced via `role="status"`, failures via
  `role="alert"`. The idempotency key is generated once per add intent and cleared on success.
- **Clear cart**: a `Clear cart` button issues `DELETE /api/cart`, is disabled while empty or
  in flight, and uses a ref guard against double clicks. Success announces how many items were
  returned to stock; failure is announced and the cart is re-fetched from the server.
- **Network realism**: after a successful add or clear the UI re-fetches product and cart, so newer
  stock or a delayed response is reflected without a full page refresh. On insufficient
  stock or a 5xx it re-fetches the product to recover the current availability.
- **Accessibility**: semantic `fieldset`/`legend`, `aria-pressed` option buttons, visible
  `:focus-visible` outlines, live regions and labelled quantity control.
- **Responsive**: a three-column grid at desktop width collapsing to one column at 760 px,
  usable at roughly 375 px and 1280 px.

---

## 8. Analytics event design

`src/analytics.ts` defines a typed event map and a single `trackEvent(name, params)` entry
point. All events share `{ event, timestamp, params }`. The default sink only dispatches an
in-page `CustomEvent` named `pdp:analytics`; **no cookie, network request or third-party SDK
is involved**. A host application can replace the sink after consent:

```ts
setAnalyticsSink((event) => {
  if (consentGranted) forwardToAnalyticsProvider(event);
});
```

| Event | Trigger | Key params | De-duplication |
|---|---|---|---|
| `view_item` | First successful product load in a mounted page; silent refetches after add/clear do not emit | `currency`, `value`, `items[]` | `viewedRef` guards once per mount |
| `select_item` | User changes an option value; clicking the already-selected value emits nothing | `item_list_id`, `item_list_name`, `interaction_type`, `items[]` | Early return on unchanged value |
| `add_to_cart` | Successful add response only; 4xx/5xx emits nothing | `currency`, `value`, `items[]` with `quantity` | One event per idempotency intent; a lost-response retry with the same key emits once |

Examples:

```json
{ "event": "view_item", "timestamp": "2026-12-21T11:00:00.000Z",
  "params": { "currency": "USD", "value": 39,
    "items": [{ "item_id": "graphite-xs", "item_name": "Aeris Everyday Tee",
                "item_variant": "Colour=graphite, Size=xs", "price": 39 }] } }
```

```json
{ "event": "select_item", "timestamp": "2026-12-21T11:00:03.000Z",
  "params": { "currency": "USD", "item_list_id": "aeris-tee-001",
    "item_list_name": "Aeris Everyday Tee", "interaction_type": "size",
    "items": [{ "item_id": "graphite-m", "item_name": "Aeris Everyday Tee",
                "item_variant": "Colour=graphite, Size=m", "price": 39 }] } }
```

```json
{ "event": "add_to_cart", "timestamp": "2026-12-21T11:00:09.000Z",
  "params": { "currency": "USD", "value": 39,
    "items": [{ "item_id": "graphite-m", "item_name": "Graphite / M",
                "item_variant": "Colour=graphite, Size=m", "price": 39,
                "quantity": 1 }] } }
```

`item_variant` is produced by `variantLabel()` as `OptionName=rawValue` pairs (e.g. `Size=xs`),
so it uses the option value, not the display label (`XS`).

**Privacy boundary.** Allowed: catalogue IDs/names, option names and raw values, integer-derived prices,
`currency`, `quantity`, `interaction_type`, ISO timestamp. Never included: tokens,
`Idempotency-Key`, user/customer identifiers, email, IP, free-form input, error messages or
cart totals. Prices are derived from the server response; the client never sends price to the
API. Tests assert that serialized events contain none of the forbidden markers.

`select_item` means "the user changed a variant option", not a completed purchase. For an
incomplete combination the event omits `item_id`/`price` and still records the chosen option
values (e.g. `Colour=graphite, Size`), so funnels can distinguish "exploring options" from
"selected a buyable SKU".

---

## 9. Known limitations

- Everything is in-memory: stock and cart are lost on API restart; idempotency history is
  process-local. A database is required for multiple workers or durable carts.
- No authentication, checkout, payment or production deployment — deliberately out of scope.
- The optimistic-free design re-fetches after every add; this is simpler to reason about but
  costs two extra requests. No rollback strategy is needed because no optimistic state is kept.
- Analytics emission is transport-agnostic and local-only; forwarding to a real provider
  requires a consent gate and a privacy review, which are out of scope here.
- CORS is restricted to the local dev server; adjust before any other deployment.
- In the sandbox used to prepare this deliverable, the Vite CLI hangs at startup even with
  an empty config (esbuild and Node work normally). Frontend tests were therefore run with
  Node's built-in test runner. On a normal development machine `npm run dev` / `npm run build`
  work as documented; the API server was verified end-to-end here with live HTTP requests.
