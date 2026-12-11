"""Encrypt a private holdings file into data/vault.json for the locked "My portfolio" tab.

The plaintext holdings and the passphrase never enter this repo. The site decrypts the
vault in the viewer's browser (WebCrypto) after they type the passphrase.

    python scripts/seal_holdings.py /path/to/holdings.json /path/to/passphrase.txt

Format: AES-256-GCM, key from PBKDF2-HMAC-SHA256 (600,000 iterations, 16-byte random salt),
12-byte random IV; salt/iv/ciphertext base64. Needs the `cryptography` package (local use only).
"""
import base64
import json
import os
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import save, now_iso  # noqa: E402

ITER = 600_000


def seal(plain, pw):
    """Encrypt bytes with a passphrase; returns the vault dict the site can open."""
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(pw.encode())
    ct = AESGCM(key).encrypt(iv, plain, None)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITER, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct), "sealed": now_iso()}


def unseal(vault, pw):
    """Decrypt a vault dict made by seal(); returns bytes."""
    d = base64.b64decode
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=d(vault["salt"]), iterations=vault["iter"]).derive(pw.encode())
    return AESGCM(key).decrypt(d(vault["iv"]), d(vault["ct"]), None)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    plain = open(sys.argv[1], "rb").read()
    json.loads(plain)  # must be valid JSON
    pw = open(sys.argv[2], encoding="utf-8").read().strip()
    save("vault.json", seal(plain, pw))
    print(f"sealed {len(plain)} bytes into data/vault.json")


if __name__ == "__main__":
    main()
