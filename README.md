# Stock Tracker

Stock Tracker watches prices on Amazon.in and Flipkart, and messages you on Telegram or by email when a product reaches your target price or comes back in stock.

**[Open the site](https://stock-tracker-v2-mzcr.onrender.com)** · **[Try the demo, no account needed](https://stock-tracker-v2-mzcr.onrender.com/#/demo)**

The site runs on a free server that rests from 3 to 6 AM India time, so the first page can take about a minute then.

![Home page asking whether to buy the headphones today, with the answer "Not yet"](docs/screenshots/home.png)

The page answers one question: should I buy it today? The colour and the words change as the price nears your target, and you set the target by dragging it on the price graph.

| At your target | All your products |
|---|---|
| ![Green product page with the answer "Buy it"](docs/screenshots/buy.png) | ![Product list with Buy it, Almost and Not yet](docs/screenshots/list.png) |
| **Close to your target** | **What changed** |
| ![Orange product page with the answer "Almost" and how far the price is above the target](docs/screenshots/product.png) | ![Updates page listing price changes and messages by day](docs/screenshots/updates.png) |

The screenshots show the demo: real names, photos and prices from 24 December 2026, with sample targets and price history.

## What it does

- Watches up to five products per account from a link or product code, with photo, price, discount, rating and stock.
- Checks each product two to four times a day, depending on how many the site follows, or when you press **Check now**. Without Telegram or email alerts, a product is checked for its first seven days, and goes on once you connect one.
- Sorts your products by distance from target, price, biggest drop or newest, each with a small price graph.
- Draws the price history with its lowest and highest price. Once it has prices from 14 days, it says whether today's price is good compared with the usual one, and suggests a target that is worth waiting for.
- Compares one product on Amazon and Flipkart. Add the second link, confirm that it is the same product, and see which shop is cheaper, with both price histories in one graph. One target counts for both, and alerts name the shop. Delivery charges, coupons and bank offers are not included. The [keyboard in the demo](https://stock-tracker-v2-mzcr.onrender.com/#/demo/keyboard) shows it.
- Shows photos, features, ratings and the seller, and for Amazon products also what buyers like and dislike and what other sellers and versions cost, when Amazon gives it.
- Follows the colour or size you chose when the Flipkart link names one. If it doesn't, it stays with the first one it sees.
- Lists what changed on an **Updates** page: prices, stock, sellers and alerts.
- Remembers what you bought and what you paid, compares it with the usual price, and tells you if it gets clearly cheaper soon after.
- Sends alerts for target prices, restocks, and price drops on products without a target, on Telegram, by email or both. Email starts only after you confirm the address, and every email has a link that stops it.
- Works from the Telegram chat too: share a product to the bot to add it, then set a target with one press, save what you paid with **I bought it**, see its price chart, pause its messages or remove it. It is the same account as the website.
- Can also tell you about the lowest price so far, a drop of 10% or more, or a new seller, and send a weekly summary. Each is off until you turn it on in Settings or with `/alerts` in the chat. Quiet hours hold messages back until they end.
- Can make a public page for one product: a link anyone can open without an account, with a preview for LinkedIn and WhatsApp. It shows the price history and nothing about you, and it stops when you say so.
- Looks the price up again for your PIN code before a target or restock alert, on Amazon and Flipkart, while free lookups last. If it can't, the message says so.

## How it works

```mermaid
flowchart LR
  Browser[React pages] --> API[FastAPI on Render]
  Timer[Its own hourly timer, with GitHub Actions as backup] --> API
  API --> DB[(PostgreSQL on Neon)]
  API --> Prices[Price services]
  API <--> Telegram
  API --> Email[Email by Brevo]
```

What happens to a product, step by step:

1. **Read.** A scheduled run asks Bright Data for the price, stock, photo and details of each product that is due.
2. **Decide.** The server compares the price with your target and with the last check, so you are not told the same thing twice.
3. **Confirm.** If you gave a PIN code, the price is looked up there again before a target or restock alert, while free lookups last. Scrape.do does this for Amazon, with Clair and Amazon Scraper API as backups, and SerpApi does it for Flipkart.
4. **Tell.** The alert waits in PostgreSQL until Telegram or the email service has accepted it.

What it is made of:

- **Pages:** React, TypeScript and Vite, in [`frontend/src/site`](frontend/src/site).
- **Server:** Python, FastAPI and SQLAlchemy. The price checker is in [`backend/app/tracker`](backend/app/tracker) and the public entry point is [`backend/app/hosted.py`](backend/app/hosted.py).
- **Price services:** Bright Data for everyday checks. For PIN codes, Scrape.do, Clair and Amazon Scraper API on Amazon, and SerpApi on Flipkart.
- **Telegram bot:** [`bot.py`](backend/app/tracker/bot.py) reads the chat and [`cards.py`](backend/app/tracker/cards.py) holds its words and buttons. It uses the same functions and limits as the website. Set `TELEGRAM_BOT=on` to let it answer, and `off` to stop it.

Two problems shaped the design:

- **Spending nothing.** The price services give a limited number of free checks, and one of them does not stop at zero. Every check is counted in the database before it is sent, with limits per person, per day and per month. A product that several people follow is checked once for all of them.
- **Not losing or repeating alerts.** An alert is saved together with the price that caused it, and marked as sent only after Telegram or the email service accepts it. The two never wait for each other, and a failed message is tried again.

## Security

- Passwords are hashed with Argon2, and sessions live in `HttpOnly` cookies that can be signed out from Settings.
- Changes need a CSRF token and must come from the site itself. Sign-in attempts are limited per account, and per visitor when the visitor's address is known.
- A forgotten password is replaced through a link sent by email or Telegram, and only by email once you have confirmed your address. It works once, for 30 minutes. A link used from the email also disconnects Telegram, so whoever reads the account's email has the last word. The answer never tells whether an email has an account, and no link is stored.
- The site's [privacy and terms page](https://stock-tracker-v2-mzcr.onrender.com/#/privacy) says in plain words what is saved and which services see it.
- Price alerts are emailed only after someone opens the link sent to that address, and they stop at 100 emails a day. Password links have their own daily share, so alerts can't use it up.
- **Delete my account** in Settings erases your email address, password, products, targets, PIN codes, purchases, messages and Telegram connection at once. Only the shared product prices stay, because they name nobody. Backups and messages already delivered can still hold your data.
- Every product request checks its owner. The public server answers only a short list of addresses.
- Keys are kept in the host's settings, not in this repository.

## Run it

The home page and the demo need only Node.js 24:

```
cd frontend
npm ci
npm run dev
```

Backend tests that need no database or internet, with Python 3.12:

```
python -m pip install -r backend/requirements-dev.txt
python -m pytest
```

This is a clean copy of a private repository, without its earlier history. Some modules, such as the first watchlist, belong to earlier stages that the current pages no longer use.

## Limits

This is a personal, non-commercial project, not connected to Amazon or Flipkart. It follows at most 60 different products at a time across all accounts. A product compared at both shops counts as two of them.
