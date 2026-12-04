# Credits
Pay-as-you-go: people add credit with stablecoins (USDG on Robinhood Chain, USDC on Ethereum, Base or Solana), and training, deployments, requests and serving spend it.

Turn it on with `ANCORE_CREDITS_ENABLED=true`. Everyone pays, owners and admins included, unless `ANCORE_CREDIT_EXEMPT_ADMINS=true`. Every charge goes to one person: the one whose key started the run, made the request or started serving.

## Prices

| What | Price | Setting |
|---|---|---|
| Training runs (sft, grpo, distill, opsd, decision), evals and promotions | GPU cost per hour + 5% platform fee, counted live while it runs, at least $0.05 a run once it starts | `ANCORE_CREDIT_MARKUP` (1.05 = a 5% fee), `ANCORE_CREDIT_MIN_RUN_USD` (0.05), `ANCORE_CREDIT_KINDS` |
| Starting any of those | needs at least this much credit | `ANCORE_CREDIT_MIN_START_USD` (1.00) |
| New deployment | one-time fee | `ANCORE_CREDIT_DEPLOY_USD` (0.50) |
| Requests to a deployment or router | per million tokens, prompt + completion | `ANCORE_CREDIT_PER_MTOK_USD` (1.00) |
| Serving machine | per hour it's up, paid by whoever started it | `ANCORE_CREDIT_SERVING_HOUR_USD` (1.00) |

GPU cost is the run's time × the machine's hourly price (`ANCORE_GPU_HOURLY_USD`, or the compute target's price). Everything that uses a GPU is charged to a person: runs to whoever started them, runs a workflow starts to the workflow's owner, the eval that follows a training run to that run's owner. Grade, judge and pipeline runs don't use a GPU and aren't charged.

The **History** on the Credits page updates every few seconds: a run in progress shows its cost so far with a "running, still counting" marker. Today's inference row shows "today, still counting" only while its deployment is ready and serving; with serving off or the deployment deleted, the recorded charge remains in history without the live marker. Same-day totals can grow again if serving resumes. Finished runs show how they ended (succeeded, failed, cancelled).

What happens at $0:

- A training run that uses up its owner's credit is stopped ("stopped: out of credit"); add credit and continue it.
- Requests get `402 Payment Required`.
- The serving machine is switched off when the person who started it runs out.

## Cost estimate before a run

Before a run is queued, Ancore estimates it: the number of steps (`max_steps`, or epochs × dataset rows ÷ rows per step), times the median seconds per step of your earlier runs of the same kind and model (a rough guess from the model's size when there are none yet), plus about 90 seconds of setup, times the GPU's hourly price plus the platform fee.

- The **New run** form shows the estimate as you edit the spec; `ancore train` prints it before queuing.
- A run is refused (402) when even `ANCORE_CREDIT_BLOCK_FACTOR` (0.75) of its estimate is more than your balance, since estimates are rough. Lower `max_steps` or add credit.
- `POST /v1/projects/{id}/runs/estimate` with `{"kind", "spec"}` returns the estimate without queuing anything.

## Refunds

A run that fails because of the platform is refunded in full: the GPU machine became unreachable, the SSH connection failed, or the worker hit an error of its own. It shows in your history as a charge and a matching refund. Failures in your own code, data or spec (a crash in training, a bad dataset, a grader error) aren't refunded, and neither are runs you stop yourself.

## Low credit alerts

- Under `ANCORE_CREDIT_LOW_USD` ($2.00) the console shows a banner on every page, red at $0.
- Ancore sends an alert, at most once a day, when your balance drops under that line, and right away when a run or the serving machine is stopped for lack of credit, or a run is refunded.
- Alerts go by email when SMTP is set, and to a webhook when `ANCORE_ALERT_WEBHOOK_URL` is set. The webhook gets JSON: `{"event", "email", "user_id", "subject", "message", "time", ...}` with `event` one of `credit_low`, `run_stopped_no_credit`, `serving_stopped_no_credit`, `run_refunded`.

```bash
ANCORE_SMTP_HOST=smtp.example.com
ANCORE_SMTP_PORT=587
ANCORE_SMTP_USER=ancore@example.com
ANCORE_SMTP_PASSWORD=...
ANCORE_SMTP_FROM=ancore@example.com
ANCORE_ALERT_WEBHOOK_URL=https://hooks.slack.com/...   # optional
```

## Adding credit

1 token = $1 of credit, on any of these:

| Chain | Token | Credited after |
|---|---|---|
| **Robinhood Chain** (the default) | USDG | 20 blocks (seconds) |
| Ethereum | USDC | 12 blocks (about 2.5 minutes) |
| Base | USDC | 10 blocks (about 20 seconds) |
| Solana | USDC | finalized (about 15 seconds) |

On the **Credits** page, pick a chain, then:

1. **Link your wallet** (once). Connect a browser wallet and sign a message: MetaMask, Coinbase Wallet or Rabby for Robinhood Chain, Ethereum and Base (one EVM wallet counts on all three), Phantom, Solflare or Backpack for Solana. Signing proves the wallet is yours; it costs nothing and sends nothing. A wallet can be linked to one account only.
2. **Send** the token to the deposit address shown, from a linked wallet. On EVM chains, **Send** switches your wallet to the right network and sends the transfer (you pay gas in ETH). On Solana, **Pay** opens your wallet with a Solana Pay request. Sending from any other app works too, as long as it comes *from* your linked address.
3. **Credit arrives by itself.** The worker reads each chain every 30 seconds and credits a transfer once the chain has settled it. To skip the wait, paste the transaction hash (or Solana signature) and press **Check**.

From the CLI: `ancore credits` (balance and history), `ancore credits deposit` (addresses for every chain, your wallets and deposits), `ancore credits claim <tx> --chain robinhood`.

Things to know:

- Only the listed token on each chain counts: USDC sent on Robinhood Chain, or USDG on Base, can't be credited.
- Transfers below `ANCORE_CREDIT_MIN_PURCHASE_USD` are recorded but not credited.
- A transfer from a wallet nobody has linked waits as *unmatched*. It's credited when its sender links that wallet, or an admin can assign it.
- Every transfer is credited once, however many times it's scanned or claimed.
- Sending from an exchange usually comes from the exchange's wallet, not yours, so it lands as unmatched; ask an admin to assign it.

## Setting it up

You need wallets you control to receive: one EVM address (it receives on Robinhood Chain, Ethereum and Base) and one Solana address. Ancore only needs the **addresses**; it never holds a private key.

```bash
ANCORE_CREDITS_ENABLED=true
ANCORE_CREDIT_MARKUP=1.05                             # GPU cost + 5% platform fee
ANCORE_EVM_DEPOSIT_ADDRESS=0xYourAddress
ANCORE_SOLANA_DEPOSIT_ADDRESS=YourSolanaAddress
ANCORE_CREDIT_CHAINS=robinhood,ethereum,base,solana   # leave one out to turn it off
ANCORE_DEFAULT_CHAIN=robinhood                        # shown first
ANCORE_CHAIN_NETWORK=mainnet                          # or testnet: Sepolia and Solana devnet (Robinhood has no testnet USDG)
# optional: your own RPC per chain (the public ones are rate-limited)
ANCORE_RPC_ROBINHOOD=https://robinhood-mainnet.g.alchemy.com/v2/KEY
ANCORE_RPC_ETHEREUM=
ANCORE_RPC_BASE=
ANCORE_RPC_SOLANA=
```

Token contracts used: USDG on Robinhood Chain `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` (chain 4663), USDC on Ethereum `0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48`, on Base `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`, and on Solana the mint `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`.

A Solana wallet gets its USDC account the first time someone sends it USDC (the sender's wallet creates it); the watcher picks deposits up from then on.

## Admins

The Organization page lists everyone's balance and the recent USDC deposits. **Add / remove credit** grants credit (a free trial, a refund) or takes it away, and an unmatched deposit can be assigned to a person. CLI: `ancore org grant a@b.com 10 --note trial`.
