"""Provider secrets, kept only in Windows Credential Manager."""
from __future__ import annotations

from keyring.backends.Windows import WinVaultKeyring
from keyring.errors import PasswordDeleteError

SERVICE_NAME = "Trivim ASR provider"
# One entry holds 2560 bytes and text takes two bytes a character, so long
# secrets such as Google's private keys are stored in numbered pieces.
PIECE_CHARACTERS = 1200
MAX_PIECES = 10


class CredentialStoreError(Exception):
    """The vault refused an operation. Never carries the secret."""


def _piece_name(provider_key: str, index: int) -> str:
    return provider_key if index == 0 else f"{provider_key}#{index + 1}"


class CredentialStore:
    def __init__(self, service_name: str = SERVICE_NAME):
        self._service = service_name
        # Named directly so a missing vault fails instead of falling back to another store.
        self._vault = WinVaultKeyring()
        self._vault.persist = "local machine"

    def set(self, provider_key: str, secret: str) -> None:
        pieces = [secret[start:start + PIECE_CHARACTERS] for start in range(0, len(secret), PIECE_CHARACTERS)]
        if len(pieces) > MAX_PIECES:
            raise CredentialStoreError("too long")
        self.delete(provider_key)
        try:
            for index, piece in enumerate(pieces):
                self._vault.set_password(self._service, _piece_name(provider_key, index), piece)
        except Exception:
            self.delete(provider_key)  # Half a secret is worse than none.
            raise CredentialStoreError("set") from None

    def get(self, provider_key: str) -> str | None:
        pieces: list[str] = []
        try:
            while (piece := self._vault.get_password(self._service, _piece_name(provider_key, len(pieces)))) is not None:
                pieces.append(piece)
                if len(piece) < PIECE_CHARACTERS:
                    break
        except Exception:
            raise CredentialStoreError("get") from None
        return "".join(pieces) if pieces else None

    def delete(self, provider_key: str) -> None:
        for index in range(MAX_PIECES):
            try:
                self._vault.delete_password(self._service, _piece_name(provider_key, index))
            except PasswordDeleteError:
                return
            except Exception:
                raise CredentialStoreError("delete") from None

    def exists(self, provider_key: str) -> bool:
        return self.get(provider_key) is not None
