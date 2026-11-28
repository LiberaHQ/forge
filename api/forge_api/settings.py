"""Settings come from FORGE_* environment variables or the repo's .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FORGE_", env_file=REPO_ROOT / ".env", extra="ignore")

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
    credit_markup: float = 2.0  # charge = GPU cost estimate x this
    credit_min_start_usd: float = 1.0  # balance needed to start a run
    credit_min_purchase_usd: float = 5.0
    credit_max_purchase_usd: float = 1000.0
    credit_kinds: str = "sft,grpo,distill,opsd,decision"  # run kinds that use credit (add eval to charge evals)

    # Alchemy Pay On-Ramp (card): the buyer's card buys USDT that's sent to your wallet; credit = USDT received.
    alchemy_ramp_app_id: str = ""
    alchemy_ramp_secret: str = ""
    alchemy_ramp_url: str = "https://ramptest.alchemypay.org"  # prod: https://ramp.alchemypay.org
    alchemy_wallet_address: str = ""  # your USDT address
    alchemy_wallet_network: str = "TRX"  # TRX, BSC, ETH ...
    # Alchemy Pay Crypto Payment (crypto): USD-priced orders paid in USDT/USDC.
    alchemy_crypto_app_id: str = ""
    alchemy_crypto_secret: str = ""
    alchemy_crypto_url: str = "https://crypto-payment-sbx.alchemytech.cc"  # prod: https://crypto-payment.alchemytech.cc
    alchemy_crypto_tokens: str = "USDT,USDC"


@lru_cache
def get_settings() -> Settings:
    return Settings()
