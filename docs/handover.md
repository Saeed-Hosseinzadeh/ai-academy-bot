# Technical handover

## Runtime map

| Component | Responsibility |
| --- | --- |
| [Telegram handlers](../bot/handlers/) | Customer checkout, consultation forms, tickets, and admin actions |
| [Services](../services/) | Settlement, inventory assignment, chain matching, and expiry reminders |
| [Zibal callback](../webhooks/zibal.py) | Receive the gateway callback and verify the transaction before settlement |
| [Schema](../database/models.py) | Persist customers, purchases, licenses, and operational state |
| Redis | Preserve in-progress conversations across app restarts |

## Five-minute demo

On an isolated test instance, add a sample product and one dummy license as an administrator. Credit a test customer's wallet. Buy the product from the customer account, compare the wallet debit with the invoice, and retrieve the same key with `/licenses`. Finally, find the purchase in the admin report. This walkthrough uses no live bank or blockchain transfer.

## Project history

The original workspace had no Git history. No dated artifact ties a specific feature to Mordad 1405. The [withdrawal migration](../alembic/versions/85af0b852bfe_add_withdrawal_requests_table.py) records September 18, 2026 (27 Shahrivar 1405) as its creation date. The first Git import was `f179069` on November 30, 2026. The migration date documents schema work; it does not establish a production launch date.

## Release acceptance

The offline suite covers wallet checkout, callback validation, duplicate processing, stock recovery, notification retries, access control, and serialized keyboard colors. For a production rollout, verify TLS and the callback URL with the target merchant, reconcile one real Zibal payment and one confirmed TRC-20 payment against their invoices, and check actual delivery in a private Telegram chat. Keep an independent deployment host running if continuous availability is required.
