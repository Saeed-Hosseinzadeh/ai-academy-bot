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

Recovered Git history records entry-point and user-handler work on August 10–11, 2026 (Mordad 1405), followed by commits on September 18–20 (Shahrivar 1405). The original commit dates are preserved. The November 30 release and subsequent updates follow these milestones on main. A historical source archive was omitted from the public history.

## Release acceptance

The offline suite covers wallet checkout, callback validation, duplicate processing, stock recovery, notification retries, access control, and serialized keyboard colors. For a production rollout, verify TLS and the callback URL with the target merchant, reconcile one real Zibal payment and one confirmed TRC-20 payment against their invoices, and check actual delivery in a private Telegram chat. Keep an independent deployment host running if continuous availability is required.
