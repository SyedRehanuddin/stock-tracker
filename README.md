# BuyYet

**A price tracker for Amazon.in and Flipkart that answers one question: should I buy it yet?**

Set a target price for a product. BuyYet checks it several times a day, records its price history, and alerts you on Telegram or by email when the target is reached.

It is a full-stack application with a React and TypeScript frontend, a FastAPI backend and a PostgreSQL database. It runs entirely on free service tiers, and that constraint shaped much of its design.

**[Live site](https://buyyet.onrender.com)** · **[Interactive demo, no account needed](https://buyyet.onrender.com/#/demo)**

[![Tests](https://github.com/SyedRehanuddin/buyyet/actions/workflows/tests.yml/badge.svg)](https://github.com/SyedRehanuddin/buyyet/actions/workflows/tests.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-20232A?logo=react)

![Home page asking whether to buy the headphones today, with the answer "Not yet"](docs/images/home.png)

The answer and the page colour change as the price approaches the target. The target is set by dragging a line on the price graph.

| Target reached | Product list |
|---|---|
| ![Green product page with the answer "Buy it"](docs/images/buy.png) | ![Product list with the answers Buy it and Almost](docs/images/list.png) |
| **Close to the target** | **Recent changes** |
| ![Orange product page with the answer "Almost" and how far the price is above the target](docs/images/product.png) | ![Updates page listing price changes and messages by day](docs/images/updates.png) |

<details>
<summary>Mobile view</summary>
<img src="docs/images/phone.png" width="300" alt="The product list on a phone">
</details>

*The screenshots show the demo: real products and prices from 24 December 2026, with sample targets and price history.*

## Features

### Price tracking
- Add a product by link or product code. Its first price usually appears within seconds.
- Automatic checks two to four times a day, plus **Check now** on demand.
- Price history with the lowest and highest price. After 14 days of data, BuyYet rates the current price and suggests a target.
- Product details from the shop, such as features, specifications, rating and seller, where available. Amazon products can also show a summary of buyer opinions.

### Alerts
- Notifications for a reached target, a restock, or a price drop on a product without a target.
- Optional alerts for a new lowest price, a drop of 10% or more, or a new seller, plus a weekly summary and quiet hours.
- A second price check for your PIN code before a target or restock alert, while the free quota lasts. The message states whether the price was confirmed.
- A Telegram bot to add products, set targets, view price charts, and pause or remove tracking from the chat.

### Comparison and sharing
- Amazon and Flipkart prices for the same product in one graph, with one shared target. See the [keyboard in the demo](https://buyyet.onrender.com/#/demo/keyboard).
- A purchase record that alerts you if something you bought becomes clearly cheaper soon afterwards.
- Public product pages that share the price history without revealing anything about the account.

## How it works

The thick arrows show the path from a scheduled check to an alert.

```mermaid
flowchart TD
  timer(["Hourly scheduler"]) ==> read["Read the price<br/>from a price service"]
  read ==> decide{"Worth<br/>an alert?"}
  decide -- "No" --> save[("Save the price<br/>PostgreSQL")]
  decide == "Yes" ==> pin["Check again<br/>for the PIN code"]
  pin ==> queue[("Save price and alert<br/>in one transaction<br/>PostgreSQL")]
  queue ==> send["Send the alert"]
  send ==> telegram(["Telegram"])
  send ==> email(["Email"])
  send -. "Failed: try again<br/>in a later run" .-> queue
```

1. **Schedule.** The backend looks for due products every hour. A GitHub Actions workflow triggers the same run as a backup, and a database lock prevents two runs from overlapping.
2. **Read.** Bright Data supplies the regular price, stock and product details. For a new product, Scrape.do (Amazon) or SerpApi (Flipkart) is asked first because it responds faster. Both also act as a fallback when Bright Data has no answer.
3. **Decide.** The new price is compared with the target, the previous check and the last alert, so the same event isn't reported twice.
4. **Confirm.** If the user has set a PIN code, the price is requested again for that location: from Scrape.do for Amazon, with Clair and Amazon Scraper API as fallbacks, and from SerpApi for Flipkart.
5. **Deliver.** The alert stays in a PostgreSQL queue until Telegram or the email service accepts it. The two channels are independent, so a failure in one doesn't delay the other.

## Engineering decisions

**Quotas are counted before each request.** The price services have limited free quotas, and one of them doesn't stop at zero. Each request is therefore recorded in the database before it is sent. A crash can waste a check but can't exceed the limit. Separate limits apply per user, day and month, and a product followed by several users is checked only once for all of them.

**Alerts are stored together with the price that caused them.** Both are written in one database transaction, so a crash can't save one without the other. An alert is marked as sent only after the provider accepts it. Its row stays locked during delivery, which keeps two runs from sending it at the same time, and failed deliveries are retried up to a fixed limit.

**A fallback price can't trigger an alert by itself.** If the main price service is down, another service must agree before a target alert goes out. This reduces false alerts during an outage.

**Heavy image work runs outside the web server.** Removing the background from a product photo needs about 7 GB of memory, while the server has 512 MB. A GitHub Actions job runs the models and returns the result. It stores no secret: GitHub issues a short-lived signed token (OpenID Connect), and the backend verifies the signature, repository and workflow.

## Technology

| Area | Stack | Source |
|---|---|---|
| Frontend | React, TypeScript, Vite | [`frontend/src/site`](frontend/src/site) |
| Backend API | Python, FastAPI, SQLAlchemy | [`backend/app/hosted.py`](backend/app/hosted.py) |
| Tracking and alerts | Provider fallbacks, quotas, alert queue | [`backend/app/tracker`](backend/app/tracker) |
| Database | PostgreSQL on Neon, Alembic migrations | [`backend/migrations`](backend/migrations) |
| Telegram bot | Telegram Bot API with webhooks | [`bot.py`](backend/app/tracker/bot.py), [`cards.py`](backend/app/tracker/cards.py) |
| Image processing | ONNX Runtime, BiRefNet, BEN2 | [`cutouts`](cutouts) |
| Testing | pytest, Vitest, Playwright | [`backend/tests`](backend/tests), [`frontend/tests`](frontend/tests) |
| Hosting and email | Render, GitHub Actions, Brevo | [`.github/workflows`](.github/workflows) |

## Security and privacy

- **Accounts:** passwords need at least 10 characters and are hashed with Argon2id. Sessions use `HttpOnly` cookies, and state-changing requests require a CSRF token.
- **Access control:** every product request verifies ownership. Sign-in attempts are limited per account, and per visitor when the address is known.
- **Password reset:** links work once and expire after 30 minutes. The response doesn't reveal whether an account exists.
- **Account deletion:** removes the email address, password, products, targets, PIN codes, purchases, messages and Telegram connection immediately. Shared product prices remain because they identify nobody. Backups and delivered messages may still contain personal data.
- **Visitor statistics:** only daily totals are stored, without cookies or third-party analytics.
- **Secrets:** API keys are kept in the hosting environment, not in the repository.

The [privacy page](https://buyyet.onrender.com/#/privacy) lists the stored data and the services that process it.

## Getting started

### Frontend and demo

Requires Node.js 24. No API keys or database are needed.

```bash
cd frontend
npm ci
npm run dev
```

### Tests

Frontend tests, from the `frontend` folder:

```bash
npm test
```

Backend tests, from the project root, with Python 3.12:

```bash
python -m pip install -r backend/requirements-dev.txt
python -m pytest
```

These need no database or internet connection and run on every push. The PostgreSQL integration tests are opt-in: they need a separate test database and the `--run-db-integration` option.

### Full application

The full application also needs PostgreSQL and API keys for the price services. [`.env.example`](.env.example) documents the database settings.

## Known limitations

- **Capacity:** five products per account and 60 different products across all accounts. A product compared in both shops counts as two.
- **Check frequency:** prices are read a few times a day, so a short sale can be missed.
- **Inactive tracking:** without Telegram or email alerts, a product is checked for seven days. Checks resume once a channel is connected.
- **Price comparison:** delivery charges, coupons and bank offers are not included.
- **Product photos:** some keep their background because the job rejects results that don't look clean.
- **Availability:** the free server sleeps from 3 to 6 AM India time. The first page can take about a minute to load during those hours.

## License

The code is available under the [MIT License](LICENSE).

The license doesn't cover product names, logos and photos, which belong to their owners. The Big Shoulders and Public Sans fonts are under the [SIL Open Font License](backend/app/tracker/fonts/LICENSE). The image models are downloaded separately and keep their own licenses.

## About the project

BuyYet is a personal, non-commercial project by [Syed Rehanuddin](https://github.com/SyedRehanuddin). It is not affiliated with Amazon or Flipkart.

BuyYet is free to use. If it saved you money, you can [buy me a coffee](https://buymeacoffee.com/syedrehan).
