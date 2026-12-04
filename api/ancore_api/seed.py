"""Create an org, a user and an API key.  The key is printed once; save it.

uv run python -m ancore_api.seed --email you@example.com --org personal
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from .db import SessionLocal
from .models import ApiKey, Org, User
from .security import new_api_key


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--email", required=True)
    ap.add_argument("--org", default="personal")
    ap.add_argument("--name", default="")
    ap.add_argument("--key-name", default="laptop")
    args = ap.parse_args()

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == args.email))
        if user is None:
            org = Org(name=args.org)
            db.add(org)
            db.flush()
            user = User(org_id=org.id, email=args.email, name=args.name, role="owner")
            db.add(user)
            db.flush()
            print(f"Created org '{args.org}' and user {args.email}")
        else:
            print(f"User {args.email} exists; adding a new API key")
        key, prefix, key_hash = new_api_key()
        db.add(ApiKey(user_id=user.id, name=args.key_name, prefix=prefix, key_hash=key_hash))
        db.commit()
    print("\nYour API key (shown once, store it somewhere safe):\n")
    print(f"  {key}\n")


if __name__ == "__main__":
    main()
