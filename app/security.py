
from pwdlib import PasswordHash

# Use Argon2 to hash and verify passwords securely.
password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Return a secure hash of the supplied password."""
    return password_hash.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str,
) -> bool:
    """Check whether a password matches its stored hash."""
    return password_hash.verify(plain_password, hashed_password)
