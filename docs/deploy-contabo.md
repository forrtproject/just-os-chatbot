# Temporary hosting on a Contabo VPS

How to run the public bot (`web-prod`) on a rented Contabo server until it moves to the University of Münster servers ([deployment-checklist.md](deployment-checklist.md)). The widget stays on forrt.org; only the backend runs here. Answers come from **OpenRouter** instead of uniGPT for this period.

Status: written 13 December 2026, not yet carried out. Prices were read from contabo.com that day; check them at checkout.

## Why Contabo, and which plan

The bot loads bge-m3 and the whole index into memory. Measured on the dev server with PR #83 (one worker, full index of 166,449 chunks): **3.3 GB at rest**. Before #83 it was 3.9 GB at rest and 3.8–4.3 GB under load (10 parallel questions, 26 Nov). A 4 GB server is too tight once the OS, Redis and Docker are added; 8 GB leaves room. No GPU is needed: embedding and search take ~0.2 s of CPU per question, and the answer time is OpenRouter's.

| Plan (Contabo "Cloud VPS") | vCPU | RAM | Disk | Price shown, 24-month term |
|---|---|---|---|---|
| **Cloud VPS 4** (enough) | 4 | 8 GB | 100 GB SSD | €5.76/month (list €6.40) |
| Cloud VPS 6 (headroom, NVMe) | 6 | 12 GB | 100 GB NVMe or 200 GB SSD | €7.06/month (list €8.30) |

- The page only shows the 24-month price, and does not say whether it includes VAT (Germany: 19%). Shorter terms cost more and Cloud VPS 4 may have a setup fee ("Setup Fees apply to selected plans"; VPS 6 and up say "No Setup Fee"). **For a temporary server pick the monthly term and compare the total at checkout**: if VPS 4 with its setup fee costs about as much as VPS 6, take VPS 6.
- Region: **European Union (Germany)**, so the server and its logs stay in the EU.
- Image: **Ubuntu 24.04**, SSH key login.
- Also compared (13 Dec): Hetzner's small plans are often out of stock after two price rises in 2026; netcup VPS 1000 (8 GB) ~€14.50/month, more reliable; Oracle's free ARM tier (2 CPU / 12 GB) costs nothing but our image has never been built for ARM and accounts get closed without warning; the 2 GB Hetzner plan would need code changes first (API embeddings, chunk text on disk).

## Running costs

| Item | Cost |
|---|---|
| Contabo Cloud VPS 4 | ~€6–8/month with VAT, setup fee on short terms possible |
| OpenRouter, Gemma 4 answers plus banded topic checks | $0.641 per 1,000 incoming questions in the [December paired estimate](../eval/results/pairs_261210-1736.csv), including about $0.016 for [topic checks](../eval/results/classify_261205-1453.csv) |
| Additional FORRT page selection with Clef | About $0.60 per 1,000 full selections in [evaluation section 3.6](evaluation.md). This cost depends on how often selection runs and how many pages it considers. |
| HTTPS certificate (Caddy, Let's Encrypt) | free |
| Domain | `chat.forrt.org` (DNS of `forrt.org`, at Gandi) |

For a $1 daily inference budget, plan for about 1,000 incoming questions initially. At one full Clef selection per four questions, the historical estimate is $0.79 per 1,000, about 1,260 questions per dollar before additional retries and follow-up rewrites. This is a planning scenario. The paired evaluation combines separate runs and does not meter the full live request. Measure actual costs on the approved routes. Exclude hosting and [credit purchase fees](https://openrouter.ai/docs/faq) from this estimate.

Use a dedicated key for both routes and set a [daily key limit](https://openrouter.ai/docs/api_reference/limits) if the budget is daily. The application counts requests, so its 2,000/day limit cannot enforce a dollar budget.

## What changes in the repository

| Change | Status |
|---|---|
| Merge PR #83 (start-up reads the docstore once, ~0.7 GB less memory) | tested on dev 13 Dec: start-up 47 s → 33 s, first question 13.6 s → 4.2 s, normal, DOI and greeting questions answered |
| [`compose.contabo.yaml`](../compose.contabo.yaml): `web-prod` answers on OpenRouter (`BASE_URL`, `LLM_API_KEY`, `CITATION_MODEL`/`GENERAL_MODEL` = `google/gemma-4-31b-it`, `MAX_CONCURRENT_LLM_CALLS` 4) | added; `docker compose config` checked |
| `LLM_PROVIDER_ROUTING` in the same file: OpenRouter chooses the Gemma 4 provider by rules and switches to the next one when a provider fails (see below) | added; `just_os/qualle.py` `OpenAIClientManager.provider_routing`, unit test `test_provider_routing_goes_only_to_openrouter_calls_and_a_bad_value_stops_the_start` |
| Nothing else: the image, `PROD_MODE`, the banded topic check, Redis and the rate limit are those of `web-prod` in `compose.yaml` | — |

Why an override file: `web-prod` sets its uniGPT settings in `environment:`, which wins over `.env.prod`, so they can only be replaced by a second compose file. When the bot moves to Münster, stop using `compose.contabo.yaml`; nothing else needs undoing.

## Set-up (about 1 hour)

Commands run on the server as a normal user with `sudo`, unless marked *local*.

### 1. Server basics

```bash
sudo apt update && sudo apt -y upgrade && sudo apt -y install unattended-upgrades ufw git
sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
# 4 GB swap: a safety net for image builds and load peaks, not for normal running
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Turn off password login for SSH (`PasswordAuthentication no` in `/etc/ssh/sshd_config`, then `sudo systemctl restart ssh`) once your key works.

Docker: follow the official guide for Ubuntu (docs.docker.com/engine/install/ubuntu), then `sudo usermod -aG docker $USER` and log in again.

### 2. Code and keys

Create a dedicated OpenRouter key for this server. Set the approved spending limit and reset period when creating it. For the $1/day example, use a $1 limit with a daily reset (`limit_reset=daily`). The Contabo container checks the [key policy](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key) before starting Gunicorn. It stops if the key check fails, training is permitted, zero retention is optional for Google or other models, or the daily limit exceeds `OPENROUTER_DAILY_LIMIT_USD` (default 1). This check reads the limit and never changes it. Set both the key limit and this ceiling when changing the budget.

```bash
git clone https://github.com/forrtproject/just-os-chatbot.git && cd just-os-chatbot
git checkout main     # the commit you deploy; run the tests on it first (runbook.md)
cat > .env <<'EOF'
COMPOSE_FILE=compose.yaml:compose.contabo.yaml
COMPOSE_PATH_SEPARATOR=:
OPENROUTER_API_KEY=<dedicated key for this server>
EOF
chmod 600 .env
```

Unset any shell override with `unset OPENROUTER_API_KEY` before running Compose. Use `docker compose --profile prod config --quiet` to validate without displaying keys. The key goes only into this `.env` on the server, never into Git. A separate key per server lets you revoke it alone.

### 3. Data (*local*, from a machine with the index)

The image excludes `data/`. Git supplies `data/indexes/forrt_pages/` and the publication years and sheet CSVs. Copy the matching paper index, FORRT content (including the Atlas files) and cluster list from the evaluated build. The full inventory is in [deploy/kubernetes/README.md](../deploy/kubernetes/README.md) step 4.

```bash
# local, from the repository root
ssh <user>@<server> 'mkdir -p just-os-chatbot/data/lists/resources just-os-chatbot/data/indexes'
scp -r data/indexes/open_science_papers data/indexes/forrt_content <user>@<server>:just-os-chatbot/data/indexes/
scp release-data.json <user>@<server>:just-os-chatbot/
scp data/lists/resources/forrt_article_list.csv <user>@<server>:just-os-chatbot/data/lists/resources/
```

For this fresh install, run `export PROD_DATA_DIR="$PWD/data"` in the project root on the server. Verify the [release fingerprint](runbook.md#freeze-and-verify-release-data) with `python3 -m scripts.release_data --data "${PROD_DATA_DIR:?}" --check release-data.json`. Continue in this shell only on success. For an existing custom data directory, follow the update instructions below.

### 4. Build, fetch the model once, start

```bash
docker compose build web-prod
# Check the key before downloading models. Startup repeats this check.
docker compose run --rm --no-deps web-prod python -m just_os.openrouter_check
# web-prod runs with HF_HUB_OFFLINE=1: download bge-m3 (~2.3 GB) into the hf-cache volume once
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=0 web-prod \
  python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-m3')"
docker compose up -d --wait --wait-timeout 900 web-prod  # starts redis-prod too
```

Production uses a separate Redis with snapshots and append-only logging disabled. Restarting it clears chat memory and rate counters. When upgrading an existing deployment, review previous Redis snapshots and backups for retained conversations. Keep the development volume intact.

Never run plain `docker compose up -d` here: `web` (the dev service, no `PROD_MODE`, team pages open) would start too.

### 5. Prepare DNS and HTTPS

The A record of `chat.forrt.org` points to the VPS. The forrt.org widget keeps calling the old server until [Website PR #1419](https://github.com/forrtproject/forrtproject.github.io/pull/1419) changes its address, so the new server can be set up and tested first.

`web-prod` listens on `127.0.0.1:8001` only. Caddy in front gets a Let's Encrypt certificate by itself:

```bash
sudo apt -y install caddy
sudo tee /etc/caddy/Caddyfile <<'EOF'
{
    # Caddy's error lines carry the visitor's request: drop the address and headers
    log {
        format filter {
            wrap json
            fields {
                request>remote_ip delete
                request>remote_port delete
                request>client_ip delete
                request>headers delete
            }
        }
    }
}

chat.forrt.org {
    request_body {
        max_size 64KB
    }
    reverse_proxy 127.0.0.1:8001
}
EOF
```

`request_body` turns away large requests before they reach the app, which itself accepts at most 32 KB on `/chat` and 1 MB elsewhere (HTTP 413). `web-prod` already sets `PROXY_FIX_X_FOR=1` (one proxy in front), so the rate limit sees the visitor's IP. CORS allows `https://forrt.org` (`ALLOWED_ORIGINS` in `config/settings.py`).

### 6. Point the widget at the new server

Open ports 80 and 443 and run `sudo systemctl reload caddy`; Caddy then gets the certificate. Check TLS (and remove any AAAA record that does not reach the VPS). After the checks below and sign-off, merge Website PR #1419, which makes the forrt.org widget call `https://chat.forrt.org/chat`. To roll back, turn the chatbot off in that site's settings rather than reverting the pull request.

### 7. Check

```bash
curl https://chat.forrt.org/up                               # ok
curl https://chat.forrt.org/ready                            # {"status": "ready", "rag": "ok", "redis": "ok"} (~35 s after a start)
curl -s -o /dev/null -w "%{http_code}\n" https://chat.forrt.org/eval   # 404: team pages off
docker stats --no-stream                                      # web-prod ~3.3 GB
```

Then, on forrt.org: "Hello" gets the greeting, "What is a registered report?" gets an answer that cites papers, and a question naming a library DOI (e.g. 10.1177/25152459211007467) is answered from that paper.

### 8. Optional: the test chat and three team pages behind a password

`/test-chat` is the chat page with the debug panel. It posts to `/test-chat/chat`. The evaluation (`/eval`), settings (`/settings`) and topic map (`/topics`, with `/topics/map` for its frame) pages are read-only. In `PROD_MODE` all of them answer 404 unless the request carries the value of `TEST_CHAT_SECRET` in an `X-Test-Chat` header (the three pages only for GET), and `/chat` never returns debug data. On the evaluation page the reviewers show as reviewer 1, 2, and so on. The public bot serves them itself: a second copy of the bot does not fit in 8 GB of memory.

Put a long random value in the project `.env` (`TEST_CHAT_SECRET=$(openssl rand -hex 32)`), recreate `web-prod`, and let Caddy add the header after its password. `header_up` replaces anything the browser sent.

```
    @test path /test-chat /test-chat/chat /eval /settings /topics /topics/map
    handle @test {
        basic_auth {
            team <hash from `caddy hash-password`>
        }
        reverse_proxy 127.0.0.1:8001 {
            header_up X-Test-Chat <the value of TEST_CHAT_SECRET>
        }
    }
    handle {
        reverse_proxy 127.0.0.1:8001
    }
```

Without `TEST_CHAT_SECRET` the page does not exist. Test questions use the public bot's OpenRouter key, daily limit and rate limits. Nothing about them is saved, like any public question. The other team pages (arena, review, recommend, articles, architecture, feedback) stay off; open them on your own computer. Check: `curl -s -o /dev/null -w "%{http_code}\n" https://chat.forrt.org/eval` is 401 without the password (Caddy), and 404 when the app itself is asked without the header.

## Running it

- **Deploy a new version:** `git pull --ff-only && docker compose build web-prod && docker compose up -d --wait --wait-timeout 900 web-prod`. The bot is down while it loads, two to three minutes on the Contabo server; at this traffic that is acceptable. Run the tests on the commit first ([runbook.md](runbook.md)).
- **Logs:** `docker compose logs -f web-prod`. In `PROD_MODE` they show a question's length, not its text.
- **Restarts:** both services restart on their own after a crash or reboot (`unless-stopped`).
- **Update the index:** stage the complete data tree in a new directory outside the checkout. Transfer the new fingerprint to the server alongside the release. In the checkout, set the shell variable `staged` to the absolute path of the staged directory and run `python3 -m scripts.release_data --data "${staged:?}" --check release-data.json`. Only on success, set `PROD_DATA_DIR` in the project `.env` to that same path. Unset any shell override with `unset PROD_DATA_DIR`. Recreate with `docker compose up -d --wait --wait-timeout 900 web-prod`. To roll back, restore the previous path and matching image and recreate again.
- **Rotate the key:** new key on openrouter.ai, put it in `.env`, verify with `docker compose run --rm --no-deps web-prod python -m just_os.openrouter_check`, then `docker compose up -d web-prod`, ask one question, revoke the old key.
- **Backups:** retain an access-controlled copy of the evaluated data and fingerprint off the server for each release.
- **Monitoring:** alert the team if `https://chat.forrt.org/ready` fails or its JSON status differs from `ready`. A Redis outage returns HTTP 200 with `degraded`. The `/up` endpoint only checks that the process answers.

## Choosing and switching the LLM provider

OpenRouter already moves a request to another provider of the same model when one fails. `LLM_PROVIDER_ROUTING` (set in `compose.contabo.yaml`, sent with OpenRouter chat completions) adds the rules, using OpenRouter's own `provider` options, so there is no switching code of ours:

| Rule | Setting | Value | Hard or soft |
|---|---|---|---|
| Provider privacy filters | `zdr`, `data_collection` | `true`, `deny` | hard: request ZDR and deny data collection, subject to account settings below |
| Cost ceiling | `max_price` | 0.20 USD in, 0.50 USD out per 1M tokens | hard: a provider above it is never used |
| About 99% uptime | `ignore` | `open-inference` (about 90% in the last day, 16 Dec 2026) | hard, a fixed list: OpenRouter has no uptime filter; it already stops sending traffic to a provider that is failing |
| Latency | `preferred_max_latency` | p90 5 s | soft: slower providers come last, are not excluded |
| Low cost | (default balancing) | OpenRouter's default | soft |

On 16 Dec 2026 this left 10 providers for Gemma 4 31B (CoreWeave, Makora, NextBit, ModelRun, Amazon Bedrock, Crusoe, Friendli, Parasail, PrimeIntellect, DeepInfra). Provider lists and prices change: re-check them (`https://openrouter.ai/api/v1/models/google/gemma-4-31b-it/endpoints`, `https://openrouter.ai/api/v1/endpoints/zdr`) before changing the rules. If no provider meets the hard rules, the call fails and the user sees an error and can resend the question.

An OpenRouter outage still affects the whole service. The evaluation used default routing. Recheck quality and cost with the approved providers.

Production sends `zdr: true` and `data_collection: deny` on OpenRouter chat requests and on the separate [Decisions API](https://openrouter.ai/docs/guides/features/decisions) calls to Jev and Clef. Gemma pricing and speed preferences apply only to chat. Before launch, disable input/output logging and optional data sharing in [account settings](https://openrouter.ai/settings/privacy). Choose ZDR only to exclude Safety Retention endpoints. Review [retention exceptions and metadata](https://openrouter.ai/docs/guides/privacy/data-collection) separately. A no-training rule alone does not establish zero retention.

### Check model access on staging

The startup check reads the key settings without sending any questions. To check whether each model accepts requests under those settings, run this once on staging after building the Contabo image.

```bash
docker compose run --rm --no-deps web-prod python -m just_os.openrouter_check --test-models
```

This repeats the key check, then makes three billable calls with fixed examples. No visitor data is used. Expect three `PASS` lines and an exit code of zero. A failure names the affected model. Check the key’s balance, model access and provider availability before launch. Keep the privacy restrictions in place.

| Model | What a pass means | Why the chat alone can hide a failure |
| --- | --- | --- |
| Jev | Returned a valid topic label for a question about the FORRT glossary. | Some questions skip Jev. If it fails, Gemma can classify the question. |
| Clef | Returned a relevance score between 0 and 1 for a glossary page. | The bot can fall back to search results or omit optional pages. |
| Gemma | Returned non-empty text and finished normally. | A greeting can be answered without a model call. |

These checks establish availability. The key and [account settings](https://openrouter.ai/docs/guides/features/zdr) govern privacy. The offline tests simulate failed calls and verify that retries keep the privacy settings. Leave the account settings unchanged during testing.

### Check what visitors see

Use the widget connected to the staging server. Check the destination of the request in the browser first. Each message can incur charges.

1. Ask “What is preregistration?” Open one citation and check that the source supports the explanation.
2. In the same chat, ask “When should I do it?” The reply should still be about preregistration.
3. Start a new chat. Ask “Where can I find the FORRT glossary?” Follow the link and check that it opens the glossary.

Record any failure with the test step and time. Review [the privacy notice](https://github.com/forrtproject/just-os-chatbot/issues/91) separately.

## Before it goes live

- [ ] Test the final release commit and its image. PR #83 has merged into `dev`.
- [ ] Contabo account in the project's name (not a personal card), plan and term chosen at checkout.
- [ ] `chat.forrt.org` points to the VPS (A record at Gandi).
- [ ] Check the privacy notice on the FORRT widget, the only public chat. The production root redirects there. It must explain that the server runs on Contabo in Germany and that OpenRouter and its providers can process questions for topic checks (Jev), FORRT page selection (Clef), follow-up rewrites and answers (Gemma). Disclose the relevant conversation context and source extracts sent with these requests. Temporary server memory expires within an hour of the last saved exchange.
- [ ] On forrt.org, check that saving chats is optional, clearing works and the widget sends no feedback or usage signals to Google Apps Script.
- [ ] Enable spending alerts and test the response when the key runs out of credit.
- [ ] Who looks after the server until the move (updates, the uptime emails).
- [ ] Test the widget against staging and after cutover. Check a greeting, a sourced answer, a follow-up, a reset and retry after 413, 429 and 503.

## Moving to Münster later

Point the DNS record at the university's ingress ([deploy/kubernetes/README.md](../deploy/kubernetes/README.md)), stop the Contabo services, cancel the plan, and revoke this server's OpenRouter key.
