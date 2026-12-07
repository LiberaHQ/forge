"""Settings come from ANCORE_* environment variables or the repo's .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ANCORE_", env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://localhost:5432/forge"
    redis_url: str = "redis://localhost:6379/0"
    # Fernet key that encrypts project secrets. Required only when secrets are used.
    master_key: str = ""
    # Browser origins allowed to call the API (the web console), comma-separated.
    cors_origins: str = "http://localhost:3000"
    # Address clients use to reach this API (local storage upload/download links point here).
    public_url: str = "http://localhost:8800"

    # Object storage for datasets, checkpoints and traces.
    # "local": files under storage_dir, served through signed API links (good for one laptop).
    # "s3": any S3-compatible service, e.g. Cloudflare R2 (set the s3_* values below).
    storage_backend: str = "local"
    storage_dir: str = str(REPO_ROOT / ".forge-data")
    s3_endpoint_url: str = ""  # R2: https://<account-id>.r2.cloudflarestorage.com
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"
    max_upload_bytes: int = 2 * 1024**3

    # Google sign-in for the console (optional). Only allowed_emails can sign in; they join default_org.
    google_client_id: str = ""
    google_client_secret: str = ""
    allowed_emails: str = ""
    default_org: str = "personal"
    console_url: str = "http://localhost:3000"
    session_days: int = 7
    # Sign-in: API keys always work. Google and SSO buttons only when this is on (and they're configured).
    login_sso: bool = False
    # Anyone may ask for an API key on the login page (admins approve). Off: keys only come from admins.
    access_requests: bool = True
    # Single sign-on with any OpenID Connect provider (Okta, Entra ID, Auth0, Keycloak, Google Workspace...)
    oidc_issuer: str = ""  # e.g. https://dev-123.okta.com
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_name: str = "SSO"  # the login button says "Continue with <name>"
    # SCIM provisioning: the identity provider adds, updates and deactivates users with this bearer token
    scim_token: str = ""
    # Spend limit per calendar month (run cost estimates). 0 = no limit. Queued runs fail once it's reached.
    monthly_budget_usd: float = 0.0
    # Prices for statements: hosted inference per million tokens (GPU runs use the worker's hourly price)
    price_input_per_mtok_usd: float = 0.0
    price_output_per_mtok_usd: float = 0.0

    # Credits: training needs a positive balance and is charged for GPU time. Owners/admins of the main org are free.
    credits_enabled: bool = False
    credit_markup: float = 1.05  # charge = GPU cost x this: 1.05 is GPU cost per hour + a 5% platform fee
    credit_min_start_usd: float = 1.0  # balance needed to start a run
    credit_min_purchase_usd: float = 1.0  # smaller deposits are recorded but not credited
    # run kinds that use credit: everything that runs on a GPU (grade, judge and pipeline runs don't)
    credit_kinds: str = "sft,grpo,distill,opsd,decision,eval,promote"
    credit_min_run_usd: float = 0.05  # least a GPU run costs once it has started (setup, loading the model)
    credit_exempt_admins: bool = False  # true: owners/admins of the main org are never charged
    credit_deploy_usd: float = 0.50  # one-time charge for creating a deployment
    credit_per_mtok_usd: float = 1.00  # inference through the gateway, per million tokens (prompt + completion)
    credit_serving_hour_usd: float = 1.00  # per hour the serving machine is up, paid by whoever started it
    credit_low_usd: float = 2.0  # below this: a banner in the console and one alert a day
    credit_block_factor: float = 0.75  # refuse a run when even this share of its cost estimate exceeds the balance
    gpu_hourly_usd: float = 0.0  # ANCORE_GPU_HOURLY_USD, the worker's machine price, also used for estimates

    # Renting GPUs on Vast.ai for people (ancore_api/vast.py): the platform's Vast account pays Vast, people pay
    # Ancore from their credit (Vast's price x credit_markup, per minute while the GPU is theirs).
    vast_api_key: str = ""  # ANCORE_VAST_API_KEY; empty = renting is off
    vast_image: str = "vastai/pytorch"  # the image every rented GPU starts from
    vast_disk_gb: int = 40
    vast_min_vram_gb: int = 8
    vast_max_hourly_usd: float = 2.0  # most a rented GPU may cost per hour (Vast's price)
    vast_regions: str = ""  # e.g. "US,CA,DE": only offers there; empty = anywhere
    # The second source of rented GPUs (ancore_api/runpod.py), same pricing and flow; either key alone turns renting on.
    gpu_sources: str = "vast,runpod"  # ANCORE_GPU_SOURCES: which sources people can rent from (each needs its key)
    runpod_api_key: str = ""  # ANCORE_RUNPOD_API_KEY; empty = this source is off
    runpod_image: str = "runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04"  # runs sshd from PUBLIC_KEY
    ssh_public_key: str = ""  # ANCORE_SSH_PUBLIC_KEY: the key the worker uses; empty = read ~/.ssh/id_*.pub
    rental_prepay_hours: float = 1.0  # credit needed to rent: this many hours of the GPU's price
    rental_start_timeout_min: int = 25  # a GPU that isn't reachable by then is given back (and not charged)

    # Alerts (low credit, runs or serving stopped for lack of credit): email when SMTP is set, and/or a webhook.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: bool = True  # STARTTLS (port 587); set false and port 465 is not supported, use 587
    alert_webhook_url: str = ""  # gets {"event", "email", "user_id", "message", ...} as JSON

    # Stablecoin deposits read from the chain (ancore_api/chains.py): USDG on Robinhood Chain, USDC on Ethereum, Base
    # and Solana. People send from a wallet they linked; the chain is the receipt.
    credit_chains: str = "robinhood,ethereum,base,solana"  # which chains take deposits, in this order
    default_chain: str = "robinhood"  # shown first
    chain_network: str = "mainnet"  # mainnet, or testnet (Sepolia, Solana devnet; Robinhood has no testnet USDG)
    evm_deposit_address: str = ""  # your 0x address on Robinhood Chain, Ethereum and Base
    usdc_deposit_address: str = ""  # older name for evm_deposit_address
    solana_deposit_address: str = ""  # your Solana wallet (its USDC token account receives)
    rpc_robinhood: str = (
        ""  # each chain's public RPC is the default; use your own (Alchemy, QuickNode, ...) for production
    )
    rpc_ethereum: str = ""
    rpc_base: str = ""
    rpc_solana: str = ""
    base_rpc_url: str = ""  # older name for rpc_base
    robinhood_confirmations: int = 20
    ethereum_confirmations: int = 12
    base_confirmations: int = 10
    base_network: str = ""  # no longer used: see chain_network

    # Default Hugging Face organization and token for pushing custom models
    hf_org: str = ""
    hf_token: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
