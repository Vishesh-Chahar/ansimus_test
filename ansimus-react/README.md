# AnsimusAi demo (React)

```
npm install
cp .env.example .env     # set VITE_API_BASE to your backend, default http://localhost:8000
npm run dev
```

## Screens
Choose your role · Finance · Operations · Commercial · The data · Managing Director · Ask AnsimusAi · Commitments.
Styling is `src/styles/ansimus.css`, copied unchanged from the original demo (plus a few lines at the end).

## Backend wiring (openapi.json v6.0.0)
`src/api/client.js` has one function per endpoint. `src/api/live.js` is where the screens use them.

| Screen | Endpoint |
| --- | --- |
| Top bar status pill | `GET /health` |
| On load | `POST /cxo/ingest` (sample rows), `POST /cxo/workspaces` |
| Director scenarios, "Run" strip | `POST /cxo/scenario`, `POST /cxo/scenario/{run_id}/rerun` |
| "What the backend finds behind it" | `GET /cxo/drivers` (the room's belief is passed as `belief`) |
| "I will own this" | `POST /workspace/{wid}/decision`, `POST /cxo/decisions/{ws}/{step}/meta` |
| Commitments | `GET /cxo/decisions/log`, `GET /cxo/decisions/learning` |
| Ask AnsimusAi | `POST /cxo/ask` |
| The data, "Load into the backend" | `POST /cxo/ingest` |

The OpenAPI file declares every response as an untyped object, so each adapter in `live.js` reads the
fields it expects defensively and returns null if it does not recognise the shape. The screens then use the
local engine in `src/engine/engine.js` (the original demo's rules and sample data). Open the network tab once,
look at the real JSON, and tighten the adapters.

## Running against the separate backends

    cd ../schema_matching_service && uvicorn app.main:app --port 8000     # data service
    cd ../cxo_advisor            && uvicorn main:app --port 8001          # advisor (the API this UI calls)
    cd ../ansimus-react          && npm install && npm run dev            # http://localhost:5173

`VITE_API_BASE` (default `http://localhost:8001`) is the advisor's address. All history and baseline figures come from
`/cxo/series` and `/cxo/baseline`; nothing is generated in the browser. If the advisor is down the UI shows an error with "Try again".

The three director screens (Operations, Finance, Commercial) take their belief-versus-data text, options, projected outcomes, confidence,
ranking, "what it takes" and cross-function effects from `GET /cxo/decision-pack`. `/ask`, Commitments and the MD screen still use the
local engine in `src/engine/engine.js`.
