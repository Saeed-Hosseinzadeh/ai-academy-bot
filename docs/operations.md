# Operations guide

## First launch

1. Copy `.env.example` to `.env`. Obtain the Telegram token from BotFather and set `ADMIN_IDS` to a JSON array of numeric Telegram user IDs. Keep the environment file outside version control.
2. Set `POSTGRES_PASSWORD` and update `DATABASE_URL` with the same password. Percent-encode special characters in the URL. Inside Compose, the service hostnames are `db` and `redis`.
3. Run `docker compose up -d --build`. The app runs Alembic migrations before polling. Check `docker compose ps` and inspect app logs for the bot username and the start of polling. Run only one polling instance per token.
4. Open a private chat with the bot and send `/admin` from a configured admin account. Add a product and license inventory. Use `/category NAME` to create a category, `/category` to list IDs, and `/categorize PRODUCT_ID CATEGORY_ID` to assign a product.

## Payments and fulfillment

- **Zibal:** set `ZIBAL_MERCHANT` and `ZIBAL_CALLBACK_URL`. Route the public HTTPS path `/webhook/zibal` to the app's local published port (`APP_PORT`). Prices and wallet balances are in toman; gateway amounts are in rial.
- **USDT:** set `TRON_WALLET_ADDRESS` for TRC-20 payments. Each invoice displays its own exact four-decimal amount and validity window. Older invoices without a reserved address require manual reconciliation.
- **Stock and delivery:** restock a paid order through the inventory menu. A worker retries allocation and failed notifications. A network interruption after Telegram accepts a message can produce a duplicate notification of the same key.
- **Referrals:** the first and second levels earn 15% and 5% of the toman purchase value respectively. For USDT, the stored toman equivalent is used. Mark a withdrawal paid only after making the external transfer.

## Channel membership and consultation intake

Set `REQUIRED_CHANNEL` to a public channel username or numeric private-channel ID and make the bot a channel administrator. For a private channel also set `CHANNEL_INVITE_URL`. Test with a non-admin account before and after joining.

Use `/question keyword | question` for a topic-specific prompt or `/question * | question` for all applicants. List prompts with `/question` and remove one with `/question delete ID`. Filter submissions with `/leads STATUS [keyword]`.

## Upgrades and recovery

Back up PostgreSQL before an upgrade and test historical schemas on a restored copy. Investigate duplicate transaction references before applying uniqueness constraints. After pulling a release, run `docker compose up -d --build app`. Send a fresh `/start` to see the updated keyboard; old Telegram messages retain their original markup.
