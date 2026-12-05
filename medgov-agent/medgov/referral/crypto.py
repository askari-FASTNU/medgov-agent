"""End-to-end encryption between agents and the gateway.

Every agent (and the gateway) has an X25519 key pair. The public key is published in the on-chain
agent registry; the private key stays with the agent. A payload is encrypted with ECIES:
ephemeral X25519 key agreement -> HKDF-SHA256 -> AES-256-GCM, with the message id as associated data,
so a ciphertext cannot be replayed under another message id.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ALG = "X25519-HKDF-SHA256-AES256GCM"
_RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode())


def generate_keypair() -> tuple[str, str]:
    """Returns (private_key_b64, public_key_b64)."""
    sk = X25519PrivateKey.generate()
    priv = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    return _b64(priv), _b64(sk.public_key().public_bytes(**_RAW))


def _key(shared: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"medgov-referral-v1").derive(shared)


def encrypt_for(public_b64: str, plaintext: bytes, aad: str) -> dict:
    eph = X25519PrivateKey.generate()
    key = _key(eph.exchange(X25519PublicKey.from_public_bytes(_unb64(public_b64))))
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad.encode())
    return {"alg": ALG, "epk": _b64(eph.public_key().public_bytes(**_RAW)), "nonce": _b64(nonce), "ct": _b64(ct)}


def decrypt(private_b64: str, blob: dict, aad: str) -> bytes:
    sk = X25519PrivateKey.from_private_bytes(_unb64(private_b64))
    key = _key(sk.exchange(X25519PublicKey.from_public_bytes(_unb64(blob["epk"]))))
    return AESGCM(key).decrypt(_unb64(blob["nonce"]), _unb64(blob["ct"]), aad.encode())
