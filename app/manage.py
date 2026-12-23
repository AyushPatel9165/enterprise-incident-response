"""Small CLI helper for local account administration:

    python -m app.manage reset-link user@example.com
    python -m app.manage set-role user@example.com admin|analyst
"""
import sys

from app import auth, config
from app.memory import Store


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__.strip())
        return 2
    command, email = argv[1], auth.normalize_email(argv[2])
    store = Store(config.DATABASE_PATH)
    user = store.get_user_by_email(email)
    if not user:
        print(f"No user found with email: {email}")
        return 1
    if command == "reset-link":
        raw, token_hash = auth.new_token()
        store.create_password_reset(token_hash, user["id"], auth.future_iso(minutes=auth.RESET_TTL_MINUTES))
        print(f"One-time reset path (valid {auth.RESET_TTL_MINUTES} minutes):")
        print(f"/reset-password?token={raw}")
        return 0
    if command == "set-role" and len(argv) == 4 and argv[3] in ("admin", "analyst"):
        store.set_user_role(user["id"], argv[3])
        print(f"Updated {email} role to {argv[3]}")
        return 0
    print(__doc__.strip())
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
