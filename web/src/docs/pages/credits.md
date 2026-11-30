# Credits
Pay-as-you-go: people add credit by sending USDC on Base, and training, deployments, requests and serving spend it.

Turn it on with `FORGE_CREDITS_ENABLED=true`. Everyone pays, owners and admins included, unless `FORGE_CREDIT_EXEMPT_ADMINS=true`. Every charge goes to one person: the one whose key started the run, made the request or started serving.

## Prices

| What | Price | Setting |
|---|---|---|
| Training runs (sft, grpo, distill, opsd, decision), evals and promotions | GPU cost × markup, counted live while it runs, at least $0.05 a run once it starts | `FORGE_CREDIT_MARKUP` (2.0), `FORGE_CREDIT_MIN_RUN_USD` (0.05), `FORGE_CREDIT_KINDS` |
| Starting any of those | needs at least this much credit | `FORGE_CREDIT_MIN_START_USD` (1.00) |
| New deployment | one-time fee | `FORGE_CREDIT_DEPLOY_USD` (0.50) |
| Requests to a deployment or router | per million tokens, prompt + completion | `FORGE_CREDIT_PER_MTOK_USD` (1.00) |
| Serving machine | per hour it's up, paid by whoever started it | `FORGE_CREDIT_SERVING_HOUR_USD` (1.00) |

GPU cost is the run's time × the machine's hourly price (`FORGE_GPU_HOURLY_USD`, or the compute target's price). Everything that uses a GPU is charged to a person: runs to whoever started them, runs a workflow starts to the workflow's owner, the eval that follows a training run to that run's owner. Grade, judge and pipeline runs don't use a GPU and aren't charged.

The **History** on the Credits page updates every few seconds: a run in progress shows its cost so far with a "running, still counting" marker, today's requests and serving keep adding up, and finished runs show how they ended (succeeded, failed, cancelled).

What happens at $0:

- A training run that uses up its owner's credit is stopped ("stopped: out of credit"); add credit and continue it.
- Requests get `402 Payment Required`.
- The serving machine is switched off when the person who started it runs out.

## Cost estimate before a run

Before a run is queued, ancore estimates it: the number of steps (`max_steps`, or epochs × dataset rows ÷ rows per step), times the median seconds per step of your earlier runs of the same kind and model (a rough guess from the model's size when there are none yet), plus about 90 seconds of setup, times the GPU's hourly price and the markup.

- The **New run** form shows the estimate as you edit the spec; `ancore train` prints it before queuing.
- A run is refused (402) when even `FORGE_CREDIT_BLOCK_FACTOR` (0.75) of its estimate is more than your balance, since estimates are rough. Lower `max_steps` or add credit.
- `POST /v1/projects/{id}/runs/estimate` with `{"kind", "spec"}` returns the estimate without queuing anything.

## Refunds

A run that fails because of the platform is refunded in full: the GPU machine became unreachable, the SSH connection failed, or the worker hit an error of its own. It shows in your history as a charge and a matching refund. Failures in your own code, data or spec (a crash in training, a bad dataset, a grader error) aren't refunded, and neither are runs you stop yourself.

## Low credit alerts

- Under `FORGE_CREDIT_LOW_USD` ($2.00) the console shows a banner on every page, red at $0.
- ancore sends an alert, at most once a day, when your balance drops under that line, and right away when a run or the serving machine is stopped for lack of credit, or a run is refunded.
- Alerts go by email when SMTP is set, and to a webhook when `FORGE_ALERT_WEBHOOK_URL` is set. The webhook gets JSON: `{"event", "email", "user_id", "subject", "message", "time", ...}` with `event` one of `credit_low`, `run_stopped_no_credit`, `serving_stopped_no_credit`, `run_refunded`.

```bash
FORGE_SMTP_HOST=smtp.example.com
FORGE_SMTP_PORT=587
FORGE_SMTP_USER=ancore@example.com
FORGE_SMTP_PASSWORD=...
FORGE_SMTP_FROM=ancore@example.com
FORGE_ALERT_WEBHOOK_URL=https://hooks.slack.com/...   # optional
```

## Adding credit

1 USDC = $1 of credit. On the **Credits** page:

1. **Link your wallet** (once). Connect a browser wallet (MetaMask, Coinbase Wallet…) and sign a message. Signing proves the wallet is yours; it costs nothing and sends nothing. A wallet can be linked to one account only.
2. **Send USDC on Base** to the deposit address shown, from a linked wallet. Either use **Send** on the page (it switches your wallet to Base and sends the transfer) or send from any wallet or exchange withdrawal that comes *from* your linked address.
3. **Credit arrives by itself.** The worker reads USDC transfers to the deposit address from the chain every 30 seconds and credits each one after `FORGE_BASE_CONFIRMATIONS` blocks (about 20 seconds on Base). To skip the wait, paste the transaction hash and press **Check**.

From the CLI: `ancore credits` (balance and history), `ancore credits deposit` (address, wallets, deposits) and `ancore credits claim 0x…` (check a transaction).

Things to know:

- Only USDC on Base counts. Other tokens, or USDC on another network, can't be credited.
- Transfers below `FORGE_CREDIT_MIN_PURCHASE_USD` are recorded but not credited.
- USDC sent from a wallet nobody has linked waits as *unmatched*. It's credited automatically when its sender links that wallet, or an admin can assign it to someone.
- Every transfer is credited once, keyed by its transaction hash and log index, however many times it's scanned or claimed.
- Sending from an exchange usually comes from the exchange's wallet, not yours, so it lands as unmatched; ask an admin to assign it.

## Setting it up

You need a wallet you control on Base to receive USDC. ancore only needs its **address**; it never holds a private key.

```bash
FORGE_CREDITS_ENABLED=true
FORGE_CREDIT_MARKUP=2.0
FORGE_USDC_DEPOSIT_ADDRESS=0xYourReceivingAddress
FORGE_BASE_NETWORK=mainnet          # or sepolia to test with free testnet USDC
FORGE_BASE_RPC_URL=                 # optional; defaults to the public Base RPC
FORGE_BASE_CONFIRMATIONS=10
```

The public RPC is rate-limited; for production use one from a node provider (Alchemy, QuickNode, Coinbase Developer Platform…). Try it end to end on `sepolia` first: get test USDC from Circle's faucet and send it to your address.

## Admins

The Organization page lists everyone's balance and the recent USDC deposits. **Add / remove credit** grants credit (a free trial, a refund) or takes it away, and an unmatched deposit can be assigned to a person. CLI: `ancore org grant a@b.com 10 --note trial`.
