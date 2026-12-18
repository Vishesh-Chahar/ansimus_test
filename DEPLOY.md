# Putting AnsimusAi on a server for testers

One container runs everything: the data service (internal only), the advisor and the built UI, on one port, behind a login.
Testers open a web address, enter the shared username and password, and use it in their browser. Nothing runs on your laptop.

## Option A (recommended): one small server with HTTPS

What you need: a Linux server with Docker and Docker Compose (any cloud VM; **at least 1 GB RAM, 2 GB is comfortable**), and a domain or
sub-domain whose DNS A record points at the server's IP address. Ports 80 and 443 must be open.

1. Copy this folder to the server (`scp -r ansimus-deploy user@server:~/` or git).
2. `cp .env.example .env` and edit it:
   - `DOMAIN` is the address testers will open.
   - `ANSIMUS_BASIC_AUTH=user:password` is the one login you hand out. The app refuses to start on a public address without it.
   - `GROQ_API_KEY` is optional and turns on /ask. Set a spending limit on the key in the Groq console first (see "Cost and abuse").
3. `docker compose up -d --build`. The first build takes several minutes.
4. Wait about a minute (the first start generates the demo data), then open `https://your-domain`. Caddy gets the HTTPS certificate by itself.
5. Send testers the address, the username and the password.

Day to day: `docker compose logs -f app` (logs), `docker compose pull && docker compose up -d --build` (update after you change the code),
`docker compose down` (stop; data is kept in the `ansimus-data` volume), `docker compose down -v` (stop and wipe all data, decisions included).

## Option B: Render (what `render.yaml` is for)

Yes, this runs on Render as one Docker web service. The kit includes a Blueprint (`render.yaml`) and a Dockerfile that Render builds itself.

1. Put the kit in a **private** Git repository (GitHub, GitLab or Bitbucket) with `render.yaml` at the root of the repo.
   (`git init && git add . && git commit -m kit`, then push. The included `.gitignore` keeps `.env` out.)
2. In the Render dashboard choose **New, then Blueprint**, pick the repo, and Render reads `render.yaml`.
3. It asks for two values: `ANSIMUS_BASIC_AUTH` (`user:password`, the login you give testers) and `GROQ_API_KEY` (optional, leave blank to switch /ask off).
4. Apply. The first build takes several minutes. Then open the `https://ansimus.onrender.com`-style address Render shows and sign in.
   Render provides HTTPS itself, and it sets `PORT`, which the app listens on automatically.

No Blueprint? Create a Web Service from the repo, choose **Docker**, set Health Check Path to `/health`, add the same environment
variables (`ANSIMUS_BASIC_AUTH`, `GROQ_API_KEY`, `ANSIMUS_HOST=0.0.0.0`, `ANSIMUS_DATA_DIR=/data`) and attach a disk mounted at `/data`.

### Which Render plan (as published by Render in December 2026; check the pricing page before you commit)

| Plan | RAM / CPU | Price | Fit for this app |
|---|---|---|---|
| Free | 512 MB / 0.1 CPU | $0 | **Not recommended for testers.** It sleeps after 15 minutes without traffic and takes about a minute to wake, and its disk is wiped on every sleep, restart and redeploy, so the demo data is rebuilt each time (on a 0.1 CPU share, slower than the 11 seconds we measured here) and every tester's commitments are lost. Fine for a one-off demo to yourself. |
| **Starter** | 512 MB / 0.5 CPU | $7 a month | **The one to try.** Always on, and it can attach a persistent disk. Peak memory measured here was 356 MB, so it fits, with limited headroom. |
| Standard | 2 GB / 1 CPU | $25 a month | Move here if the logs show the service being restarted for running out of memory, or if many testers use it at once. |

A persistent disk is a separate, small charge (a third-party price summary says about $0.25 per GB a month; the blueprint asks for 1 GB). A service with a
disk has a short pause when you redeploy, and the disk is what keeps the database and the decision log across restarts. Choose **Singapore** as the region for testers in India
(the blueprint already does).

If the deploy fails or the service keeps restarting, open the service's **Logs**. The app prints why it stopped. The two common causes are a missing
`ANSIMUS_BASIC_AUTH` (it refuses to start without one) and running out of memory on the 512 MB plan.

## What testers will experience

- The browser asks for the username and password once.
- The first visit after a cold start may show "Running the scenarios…" for up to a minute while the demo data is generated. After that,
  screens open in under a second.
- **Everyone shares one dataset and one decision log on the server.** Commitments made by one tester appear in the Commitments page for all.
  Some state (the commitments list the page shows, "why" edits) is also kept in each tester's own browser.
- /ask works only if you set `GROQ_API_KEY`; otherwise it says so.

## Security, plainly

This is a prototype with no user accounts. What the kit does, and does not, protect:

- **Done:** one shared login on everything except `/health`; the app refuses to start publicly without it; the data service is never exposed
  (it listens on 127.0.0.1 inside the container); the container runs as a non-root user; HTTPS via Caddy (Option A) or the platform (Option B).
- **Not done:** per-user accounts, rate limiting, audit of who did what. The advisor's SQL tool has no statement allow-list, and CORS is open.
  These matter little behind the login with synthetic data, and a lot if you ever load real client data. Do not load real data on this setup.
- **Never open it with `ANSIMUS_ALLOW_OPEN=1`** unless it is on a private network. Without HTTPS, the password travels in clear text.

## Cost and abuse

- Server: a 1 to 2 GB VM is typically a few US dollars a month. The process used about 360 MB with the demo data loaded.
- **The Groq key is the real cost risk.** Anyone with the login can ask questions, and each question spends your key. Create a key just for
  this, cap its spend in the Groq console, and rotate it when the test ends. Leave `GROQ_API_KEY` empty if you do not need /ask.

## What was and was not tested

Tested here, on Linux without Docker: the UI built exactly as the Dockerfile builds it (same-origin API); peak memory through a cold start, the data run and all three decision packs (356 MB); the entrypoint taking a root-owned disk and running the app as an unprivileged user that can still write and load its data; the launcher refusing to start
publicly without a login; the login gate (open `/health`, 401 without or with a wrong password, 200 with the right one, data seeded
through the gate); a platform-style `PORT`; the data service refused from outside; restart keeping the data.
**Not tested:** the Docker image build, docker compose, Caddy and certificate issuance, DNS, the `render.yaml` Blueprint on Render itself (its format was checked against Render's documentation, not deployed), and any real host. Expect to fix small things on the
first deploy; the logs (`docker compose logs`) will say what.
