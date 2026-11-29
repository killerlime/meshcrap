"""Offline parsing for Meshtastic contact links; no network or radio access."""
import base64
import binascii
import hashlib
import re
import unicodedata
from urllib.parse import urlsplit

from google.protobuf.message import DecodeError
from meshtastic.protobuf import admin_pb2, mesh_pb2

MAX_URL_LENGTH = 4096
MAX_CONTACT_BYTES = 1024
_ID = re.compile(r"![0-9a-fA-F]{8}\Z")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}\Z")


def _name(value, label, limit):
    if not value.strip() or len(value.encode("utf-8")) > limit:
        raise ValueError(f"Contact {label} must contain 1–{limit} UTF-8 bytes.")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError(f"Contact {label} cannot contain control characters.")
    return value


def _sanitized(contact):
    if not 4 <= contact.node_num < 0xFFFFFFFF or not contact.HasField("user"):
        raise ValueError("The link does not contain a valid contact identity.")
    identity = f"!{contact.node_num:08x}"
    user = contact.user
    if user.id and (not _ID.fullmatch(user.id) or user.id.lower() != identity):
        raise ValueError("The contact's node ID does not match its node number.")
    long_name = _name(user.long_name, "long name", 39)
    short_name = _name(user.short_name, "short name", 4)
    public_key = bytes(user.public_key)
    if len(public_key) not in (0, 32) or public_key == bytes(32):
        raise ValueError("Contact public key must be absent or be a nonzero 32-byte key.")
    for name in ("hw_model", "role"):
        enum = mesh_pb2.User.DESCRIPTOR.fields_by_name[name].enum_type
        if getattr(user, name) not in enum.values_by_number:
            raise ValueError("The contact uses an unsupported hardware model or role.")

    # Rebuild from an allowlist rather than forwarding unknown protobuf fields,
    # a MAC address, or the sender's trust/block decisions to the receiver.
    clean = admin_pb2.SharedContact(node_num=contact.node_num)
    clean.user.id = identity
    clean.user.long_name = long_name
    clean.user.short_name = short_name
    clean.user.hw_model = user.hw_model
    clean.user.role = user.role
    clean.user.public_key = public_key
    clean.user.is_licensed = user.is_licensed
    if user.HasField("is_unmessagable"):
        clean.user.is_unmessagable = user.is_unmessagable
    clean.should_ignore = False
    clean.manually_verified = False
    return clean


def parse_contact_url(value):
    """Decode a canonical contact link locally and return a safe SharedContact."""
    if not isinstance(value, str) or not value or len(value) > MAX_URL_LENGTH:
        raise ValueError("Paste a Meshtastic contact link of at most 4096 characters.")
    value = value.strip()
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("The contact link contains invalid characters.")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise ValueError("Enter a valid Meshtastic contact link.") from None
    if parts.scheme.lower() != "https" or parts.netloc.lower() != "meshtastic.org":
        raise ValueError("Use an HTTPS contact link from meshtastic.org.")
    if parts.path in ("/e", "/e/"):
        raise ValueError("This is a channel link. Use a node/contact sharing link instead.")
    if parts.path not in ("/v", "/v/") or "?" in value.partition("#")[0]:
        raise ValueError("Use a Meshtastic node/contact link beginning https://meshtastic.org/v/#.")
    encoded = parts.fragment
    if not _BASE64URL.fullmatch(encoded) or len(encoded) > 4 * ((MAX_CONTACT_BYTES + 2) // 3):
        raise ValueError("The contact link contains an invalid encoded contact.")
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("The contact link contains an invalid encoded contact.") from None
    canonical = base64.urlsafe_b64encode(raw).decode("ascii")
    if len(raw) > MAX_CONTACT_BYTES or encoded not in (canonical, canonical.rstrip("=")):
        raise ValueError("The contact link contains an invalid encoded contact.")
    contact = admin_pb2.SharedContact()
    try:
        contact.ParseFromString(raw)
    except (DecodeError, ValueError):
        raise ValueError("The contact link could not be decoded.") from None
    return _sanitized(contact)


def contact_preview(contact):
    """Return display-only identity details, never raw link or key material."""
    clean = _sanitized(contact)
    key = bytes(clean.user.public_key)
    fingerprint = hashlib.sha256(key).hexdigest() if key else ""
    return {
        "node_id": clean.user.id,
        "long_name": clean.user.long_name,
        "short_name": clean.user.short_name,
        "public_key_fingerprint": " ".join(fingerprint[i:i + 4] for i in range(0, len(fingerprint), 4)),
        "has_public_key": bool(key),
        "hardware": mesh_pb2.User.DESCRIPTOR.fields_by_name["hw_model"].enum_type.values_by_number[clean.user.hw_model].name,
        "role": mesh_pb2.User.DESCRIPTOR.fields_by_name["role"].enum_type.values_by_number[clean.user.role].name,
    }
