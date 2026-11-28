# Credits
Pay-as-you-go training: people add credit by sending USDC on Base, and runs spend it.

When `FORGE_CREDITS_ENABLED=true`, every run kind in `FORGE_CREDIT_KINDS` (training by default) needs at least `FORGE_CREDIT_MIN_START_USD` of credit to start. When it ends it's charged its GPU cost estimate × `FORGE_CREDIT_MARKUP`. A run that uses up its owner's credit mid-way is stopped. Owners and admins of the main org are never charged.

## Adding credit

1 USDC = $1 of credit. On the **Credits** page:

1. **Link your wallet** (once). Connect a browser wallet (MetaMask, Coinbase Wallet…) and sign a message. Signing proves the wallet is yours; it costs nothing and sends nothing. A wallet can be linked to one account only.
2. **Send USDC on Base** to the deposit address shown, from a linked wallet. Either use **Send** on the page (it switches your wallet to Base and sends the transfer) or send from any wallet or exchange withdrawal that comes *from* your linked address.
3. **Credit arrives by itself.** The worker reads USDC transfers to the deposit address from the chain every 30 seconds and credits each one after `FORGE_BASE_CONFIRMATIONS` blocks (about 20 seconds on Base). To skip the wait, paste the transaction hash and press **Check**.

From the CLI: `forge credits` (balance and history), `forge credits deposit` (address, wallets, deposits) and `forge credits claim 0x…` (check a transaction).

Things to know:

- Only USDC on Base counts. Other tokens, or USDC on another network, can't be credited.
- Transfers below `FORGE_CREDIT_MIN_PURCHASE_USD` are recorded but not credited.
- USDC sent from a wallet nobody has linked waits as *unmatched*. It's credited automatically when its sender links that wallet, or an admin can assign it to someone.
- Every transfer is credited once, keyed by its transaction hash and log index, however many times it's scanned or claimed.
- Sending from an exchange usually comes from the exchange's wallet, not yours, so it lands as unmatched; ask an admin to assign it.

## Setting it up

You need a wallet you control on Base to receive USDC. forge only needs its **address**; it never holds a private key.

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

The Organization page lists everyone's balance and the recent USDC deposits. **Add / remove credit** grants credit (a free trial, a refund) or takes it away, and an unmatched deposit can be assigned to a person. CLI: `forge org grant a@b.com 10 --note trial`.
