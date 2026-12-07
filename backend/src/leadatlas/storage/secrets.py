"""Secrets at rest and the cursor signing key (05-storage.md section 9).

Sub-keys come from ``LEADATLAS_SECRET_KEY`` by HKDF-SHA256 with salt ``leadatlas.v1``. Phase 1
stores no encrypted column yet; ``SecretBox`` is ready for the SMTP and proxy tables of 08/10.
"""

import base64
from collections.abc import Sequence

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from leadatlas.domain.errors import ConfigError, StorageError

MIN_SECRET_LEN = 32
SALT = b"leadatlas.v1"
FERNET_INFO = b"storage.fernet.v1"
CURSOR_INFO = b"storage.cursor.v1"
KEY_BYTES = 32
UNDECRYPTABLE = "secret cannot be decrypted; check LEADATLAS_SECRET_KEY"


def _checked(secret: SecretStr) -> bytes:
    value = secret.get_secret_value()
    if len(value) < MIN_SECRET_LEN:
        msg = f"LEADATLAS_SECRET_KEY must be at least {MIN_SECRET_LEN} characters"
        raise ConfigError(msg)
    return value.encode()


def derive_key(secret: SecretStr, info: bytes) -> bytes:
    """32 bytes derived from the master secret for one purpose (``info``)."""
    hkdf = HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=SALT, info=info)
    return hkdf.derive(_checked(secret))


def cursor_key(secret: SecretStr) -> bytes:
    """HMAC key for keyset cursors; rotating the master secret invalidates open cursors."""
    return derive_key(secret, CURSOR_INFO)


class SecretBox:
    """Fernet encryption of stored secrets with key rotation (``MultiFernet``).

    ``encrypt`` uses the current key; ``decrypt`` tries the current key, then the previous ones.
    """

    def __init__(self, current: SecretStr, previous: Sequence[SecretStr] = ()) -> None:
        keys = [current, *previous]
        self._fernet = MultiFernet(
            [Fernet(base64.urlsafe_b64encode(derive_key(k, FERNET_INFO))) for k in keys]
        )

    def __repr__(self) -> str:
        return "SecretBox(<redacted>)"

    def encrypt(self, plaintext: str) -> str:
        """Ciphertext token of ``plaintext`` under the current key."""
        return self._fernet.encrypt(plaintext.encode()).decode("ascii")

    def decrypt(self, token: str) -> SecretStr:
        """Plaintext of ``token``; ``StorageError`` when no configured key opens it."""
        try:
            return SecretStr(self._fernet.decrypt(token.encode("ascii")).decode())
        except (InvalidToken, UnicodeError) as exc:
            raise StorageError(UNDECRYPTABLE) from exc

    def rotate(self, token: str) -> str:
        """Re-encrypt ``token`` under the current key."""
        try:
            return self._fernet.rotate(token.encode("ascii")).decode("ascii")
        except (InvalidToken, UnicodeError) as exc:
            raise StorageError(UNDECRYPTABLE) from exc
