# Credits
Pay-as-you-go training: people buy credit by card or crypto, and runs spend it.

When `FORGE_CREDITS_ENABLED=true`, every run kind in `FORGE_CREDIT_KINDS` (training by default) needs at least `FORGE_CREDIT_MIN_START_USD` of credit to start. When it ends it's charged its GPU cost estimate × `FORGE_CREDIT_MARKUP`. A run that uses up its owner's credit mid-way is stopped. Owners and admins of the main org are never charged.

## Buying credit

On the **Credits** page (or `forge credits buy 20 --method card`), pick an amount and a method:

| Method | Provider | What happens |
|---|---|---|
| Card | Alchemy Pay On-Ramp | The card pays for USDT delivered to your platform wallet; the USDT that arrives becomes credit (1 USDT = $1) |
| Crypto | Alchemy Pay Crypto Payment | A USD-priced order paid in USDT or USDC; credit is added once Alchemy Pay's API confirms it's completed |

Webhooks are verified (HMAC-SHA256 for On-Ramp, SHA-512 for Crypto Payment), crypto orders are re-checked with Alchemy Pay before crediting, and a payment is credited once however often a webhook repeats.

## Setting it up

1. Apply for a merchant account with Alchemy Pay (BD@alchemypay.org): business verification, then app IDs and secrets for On-Ramp and Crypto Payment, a sandbox account, and your server's outgoing IP on their whitelist.
2. In `.env`:

```bash
FORGE_CREDITS_ENABLED=true
FORGE_CREDIT_MARKUP=2.0
FORGE_ALCHEMY_RAMP_APP_ID=...
FORGE_ALCHEMY_RAMP_SECRET=...
FORGE_ALCHEMY_WALLET_ADDRESS=...      # where card payments' USDT goes
FORGE_ALCHEMY_WALLET_NETWORK=TRX
FORGE_ALCHEMY_CRYPTO_APP_ID=...
FORGE_ALCHEMY_CRYPTO_SECRET=...
```

3. Give Alchemy Pay these webhook URLs: `<api>/v1/payments/alchemy/ramp` and `<api>/v1/payments/alchemy/crypto` (HTTPS in production). The sandbox URLs are the defaults; for live payments set `FORGE_ALCHEMY_RAMP_URL=https://ramp.alchemypay.org` and `FORGE_ALCHEMY_CRYPTO_URL=https://crypto-payment.alchemytech.cc`.

## Admins

The Organization page lists everyone's balance and recent purchases; **Add / remove credit** grants credit (a free trial, a refund) or takes it away. CLI: `forge org grant a@b.com 10 --note trial`.
