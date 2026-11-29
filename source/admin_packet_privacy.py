"""Keep administrative payloads out of ordinary packet history.

Use only at a persistence/export boundary, not on the shared receive packet.
Admin replies can contain credentials and session passkeys, including in raw
protobuf objects and fields added by future protocol versions. Keeping a small
typed envelope is safer than attempting to identify every secret field.
No radio client or protobuf dependency is imported.
"""
import math
import re

_ADMIN_PORT = 6
_NODE_ID = re.compile(r"![0-9a-fA-F]{8}\Z")
_UINT_FIELDS = (
    "id", "from", "to", "channel", "rxTime", "rx_time", "hopStart",
    "hop_start", "hopLimit", "hop_limit", "relayNode", "relay_node",
    "nextHop", "next_hop",
)
_BOOL_FIELDS = ("wantAck", "want_ack", "viaMqtt", "via_mqtt", "pkiEncrypted", "pki_encrypted")
_NUMBER_FIELDS = ("rxSnr", "rx_snr", "rxRssi", "rx_rssi")
_ID_FIELDS = ("fromId", "toId", "_collectorReceiverId")
_ENUM_FIELDS = {
    "priority": frozenset(("UNSET", "MIN", "BACKGROUND", "DEFAULT", "RELIABLE",
                           "RESPONSE", "HIGH", "ALERT", "ACK", "MAX")),
    "transportMechanism": frozenset(("TRANSPORT_INTERNAL", "TRANSPORT_LORA",
                                      "TRANSPORT_LORA_ALT", "TRANSPORT_SERIAL",
                                      "TRANSPORT_TCP", "TRANSPORT_MQTT",
                                      "TRANSPORT_MULTICAST", "TRANSPORT_API")),
    "_collectorObservationType": frozenset(("LIVE", "BUFFERED", "UNKNOWN")),
}


def _admin_port(value):
    return (type(value) is int and value == _ADMIN_PORT) or (
        type(value) is str and value in ("ADMIN_APP", "6")
    )


def _decoded_is_admin(decoded):
    if isinstance(decoded, dict):
        return _admin_port(decoded.get("portnum")) or "admin" in decoded
    # Meshtastic publishes the original protobuf as packet["raw"].
    return _admin_port(getattr(decoded, "portnum", None))


def is_admin_packet(packet):
    """Recognize normal SDK dictionaries and their optional raw protobuf."""
    if not isinstance(packet, dict):
        return False
    if _admin_port(packet.get("portnum")) or _decoded_is_admin(packet.get("decoded")):
        return True
    raw = packet.get("raw")
    if isinstance(raw, dict):
        return _admin_port(raw.get("portnum")) or _decoded_is_admin(raw.get("decoded"))
    return _decoded_is_admin(getattr(raw, "decoded", None))


def _uint(value):
    return type(value) is int and 0 <= value <= 0xFFFFFFFF


def packet_for_persistence(packet):
    """Return a safe admin envelope without changing any shared input.

    Non-admin packets are returned unchanged, avoiding copies in the normal RF
    collection path. For admin packets, no original mutable container, payload,
    unknown field, key, or raw object is retained. This is a storage boundary,
    not authentication of the received packet.
    """
    if not is_admin_packet(packet):
        return packet
    result = {}
    for name in _UINT_FIELDS:
        value = packet.get(name)
        if _uint(value):
            result[name] = value
    for name in _BOOL_FIELDS:
        value = packet.get(name)
        if type(value) is bool:
            result[name] = value
    for name in _NUMBER_FIELDS:
        value = packet.get(name)
        if (type(value) is float and math.isfinite(value)) or (
            type(value) is int and -(2**31) <= value < 2**31
        ):
            result[name] = value
    for name in _ID_FIELDS:
        value = packet.get(name)
        if type(value) is str and _NODE_ID.fullmatch(value):
            result[name] = value
    for name, allowed in _ENUM_FIELDS.items():
        value = packet.get(name)
        if type(value) is str and value in allowed:
            result[name] = value
        elif name != "_collectorObservationType" and _uint(value):
            result[name] = value

    # Preserve request correlation, not the AdminMessage or any nested data.
    decoded = packet.get("decoded")
    safe_decoded = {"portnum": "ADMIN_APP"}
    if isinstance(decoded, dict):
        for name in ("requestId", "request_id", "replyId", "reply_id"):
            if _uint(decoded.get(name)):
                safe_decoded[name] = decoded[name]
        for name in ("wantResponse", "want_response"):
            if type(decoded.get(name)) is bool:
                safe_decoded[name] = decoded[name]
    result["decoded"] = safe_decoded
    result["_adminPayloadRedacted"] = True
    return result
