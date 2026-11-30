# AI Academy Bot

A Telegram storefront for selling digital subscriptions in Persian, Arabic, and English. Customers choose a product, pay, and receive their license in the same private chat. Staff manage inventory, support tickets, referrals, and consultation requests from an admin menu.

## Try the demo

[Open AI Academy Bot in Telegram](https://t.me/ai_academy_shop_bot), send `/start`, then use `/language` to select English. Open **Buy an account** to browse the current catalog. Exploring the menu requires no payment. The demo runs while its host computer is online.

![English customer keyboard preview generated from the bot layout](docs/menu-preview.svg)

*Menu preview generated from the customer keyboard and its English translations. Telegram controls the final colors and spacing.*

## What happens after checkout?

| Event | Customer experience |
| --- | --- |
| Zibal, TRC-20 USDT, or wallet payment confirmed | The order is settled and available license inventory is assigned. |
| Payment confirmed while inventory is empty | The payment stays recorded. The fulfillment worker checks again after a restock. |
| Telegram delivery fails | The bot retries delivery of the assigned key. Customers can also retrieve their keys with `/licenses`. |
| Subscription approaches expiry | The customer receives a renewal reminder during the final three days. |

The admin panel reports sales by product over rolling 24-hour, 7-day, and 30-day windows, with toman and USDT totals kept separate. Staff can review wallet withdrawals, define discount codes, respond to tickets, and send rate-limited broadcasts that resume after a restart.

## Run locally

Copy [.env.example](.env.example) to `.env`. Set the bot token, administrator IDs, and a database password in both PostgreSQL settings and the connection URL. From the repository root:

```sh
docker compose up -d --build
docker compose logs --tail=100 app
```

The stack uses Python, aiogram, PostgreSQL, Redis, and Alembic. Telegram polling works without a public domain. Zibal callbacks require a reachable HTTPS endpoint.

## Explore the project

- [Operations guide](docs/operations.md) — configure payments, channel membership, inventory, and admin commands.
- [Technical handover](docs/handover.md) — architecture, demo walkthrough, historical evidence, and release checks.
- [Payment settlement](services/payment_settlement.py) — how a confirmed invoice becomes an assigned license.
- [Regression tests](test_tron_worker.py) — exercise payment matching, replay handling, and restocking with local fixtures.

Run the offline suite with `python -m pip install -r requirements.txt pytest pytest-asyncio` followed by `python -m pytest -q`. Live merchant acceptance is a separate release check.

## License

This project is released under the [MIT License](LICENSE).
