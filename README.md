# BuyYet

BuyYet watches prices on Amazon.in and Flipkart. You name the price you want to pay, and it messages you on Telegram or by email when the product gets there.

**[Open BuyYet](https://buyyet.onrender.com)** · **[Try the demo, no account needed](https://buyyet.onrender.com/#/demo)**

[![Tests](https://github.com/SyedRehanuddin/buyyet/actions/workflows/tests.yml/badge.svg)](https://github.com/SyedRehanuddin/buyyet/actions/workflows/tests.yml)

![Home page asking whether to buy the headphones today, with the answer "Not yet"](docs/images/home.png)

Every product page answers one question: should I buy it today? The answer and the colour change as the price nears your target. You set the target by dragging a line on the price graph.

| At your target | All your products |
|---|---|
| ![Green product page with the answer "Buy it"](docs/images/buy.png) | ![Product list with the answers Buy it and Almost](docs/images/list.png) |
| **Close to your target** | **What changed** |
| ![Orange product page with the answer "Almost" and how far the price is above the target](docs/images/product.png) | ![Updates page listing price changes and messages by day](docs/images/updates.png) |

<details>
<summary>On a phone</summary>
<img src="docs/images/phone.png" width="300" alt="The product list on a phone">
</details>

The screenshots show the demo: real products and prices from 24 December 2026, with sample targets and price history. The free server rests from 3 to 6 AM India time, so the first page can take about a minute then.

## What it does

**Track**
- Add up to five products with a link or product code. The first price usually comes from a service that answers in seconds.
- Each product is checked two to four times a day, or when you press **Check now**.
- The price graph shows the lowest and highest price. After 14 days of prices, it also says whether today's price is good and suggests a target.
- For Amazon products it shows what buyers like and dislike, and what other sellers and versions cost, when Amazon gives it.

**Get told**
- Alerts come for a target price, a restock, or a price drop on a product without a target.
- You can turn on more: lowest price so far, a drop of 10% or more, a new seller, a weekly summary. Quiet hours hold messages back.
- If you give a PIN code, the price is looked up there again before a target or restock alert, while free lookups last. If that isn't possible, the message says so.
- The Telegram bot does most of this in the chat: share a product to add it, set a target, see the graph, pause or remove it.

**Decide**
- Compare the same product on Amazon and Flipkart in one graph, with one target for both. [The keyboard in the demo](https://buyyet.onrender.com/#/demo/keyboard) shows it.
- Save what you bought and what you paid. BuyYet tells you if it gets clearly cheaper soon after.
- Share one product on a public page with its price history and nothing about you.

## How it works

```mermaid
flowchart LR
  Browser[React pages] --> API[FastAPI on Render]
  Timer[Hourly timer, with GitHub Actions as backup] --> API
  API --> DB[(PostgreSQL on Neon)]
  API --> Prices[Price services]
  API <--> Telegram
  API --> Email[Email by Brevo]
  Cut[Photo job on GitHub Actions] <--> API
```

1. **Read.** Bright Data gives the price, stock, photo and details of each product that is due. The first look at a new product comes from Scrape.do (Amazon) or SerpApi (Flipkart). Both also step in when Bright Data has no answer.
2. **Decide.** The server compares the price with your target and with the last check, so you aren't told the same thing twice.
3. **Confirm.** For a PIN code, Scrape.do looks again on Amazon, with Clair and Amazon Scraper API as backups. SerpApi does it for Flipkart. During an outage, a backup price alone never starts an alert.
4. **Tell.** The alert waits in PostgreSQL until Telegram or the email service has accepted it.

Three problems shaped the design:

- **It had to cost nothing.** The price services give a limited number of free checks, and one of them doesn't stop at zero. Every check is counted in the database before it is sent, with limits per person, day and month. A product that several people follow is checked once for all of them.
- **Alerts must not get lost or repeat.** An alert is saved in the same step as the price that caused it, and marked as sent only after it was accepted. A failed message is tried again.
- **The server is too small for image models.** Removing a photo's background needs about 7 GB of memory, and the free server has 512 MB. So a GitHub Actions job does it and sends the picture back. It has no stored password: GitHub signs a token, and the server checks which repository and job it came from.

## Built with

| Part | Tools | Where |
|---|---|---|
| Pages | React, TypeScript, Vite | [`frontend/src/site`](frontend/src/site) |
| Server | Python, FastAPI, SQLAlchemy, Alembic | [`backend/app/hosted.py`](backend/app/hosted.py) |
| Price checks and alerts | Order of the price services, limits, comparison | [`backend/app/tracker`](backend/app/tracker) |
| Telegram bot | Telegram Bot API | [`bot.py`](backend/app/tracker/bot.py), [`cards.py`](backend/app/tracker/cards.py) |
| Photo job | ONNX Runtime with BiRefNet and BEN2 | [`cutouts`](cutouts) |
| Tests | pytest, Vitest, Playwright | [`backend/tests`](backend/tests), [`frontend/tests`](frontend/tests) |

## Security and privacy

- Passwords are hashed with Argon2. Sessions use `HttpOnly` cookies, and changes need a CSRF token.
- Every product request checks its owner. Sign-in attempts are limited per account, and per visitor when the address is known.
- Password links work once, for 30 minutes, and aren't stored. The answer never tells whether an email has an account.
- **Delete my account** erases your email, password, products, targets, PIN codes, purchases, messages and Telegram connection at once. Shared product prices stay, because they name nobody. Backups and messages already delivered can still hold your data.
- Keys are kept in the host's settings, not in this repository. The [privacy page](https://buyyet.onrender.com/#/privacy) says what is saved and which services see it.

## Run it

The home page and the demo need only Node.js 24, no keys and no database:

```
cd frontend
npm ci
npm run dev
```

Page tests, in the same folder:

```
npm test
```

Server tests that need no database or internet, with Python 3.12, from the main folder:

```
python -m pip install -r backend/requirements-dev.txt
python -m pytest
```

The full site also needs PostgreSQL and keys for the price services. [`.env.example`](.env.example) lists the database settings. The database tests run only with `--run-db-integration` and a separate test database.

## Limits

- Five products per account, and 60 different products across all accounts. A product compared at both shops counts as two.
- Without Telegram or email alerts, a product is checked for its first seven days. It goes on once you connect one.
- Compared prices don't include delivery charges, coupons or bank offers.
- Prices come from outside services a few times a day, so a short sale can be missed.
- Some photos keep their background, because the job refuses results that don't look clean.

BuyYet is free. If it saved you money, you can [buy me a coffee](https://buymeacoffee.com/syedrehan), as a small tip.

This is a personal, non-commercial project by [Syed Rehanuddin](https://github.com/SyedRehanuddin), not connected to Amazon or Flipkart. The code is a clean copy of the private repository the site runs from, so its early history isn't here.
