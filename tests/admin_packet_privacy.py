"""Offline persistence boundary tests; no radio/client imports or network."""
import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))
from admin_packet_privacy import is_admin_packet, packet_for_persistence


class AdminPacketPrivacyTests(unittest.TestCase):
    def packet(self):
        return {
            "id": 70, "from": 1001, "to": 1002, "channel": 0,
            "fromId": "!000003e9", "toId": "!000003ea",
            "rxTime": 1750000000, "rxSnr": 0.0, "rxRssi": -95,
            "hopStart": 3, "hopLimit": 2, "pkiEncrypted": True,
            "transportMechanism": "TRANSPORT_LORA",
            "_collectorReceiverId": "!000003ea",
            "_collectorObservationType": "LIVE",
            "decoded": {"portnum": "ADMIN_APP", "requestId": 41,
                        "wantResponse": False, "payload": b"synthetic-secret",
                        "admin": {"sessionPasskey": "synthetic-secret",
                                  "getConfigResponse": {"security": {
                                      "privateKey": "synthetic-secret"}}}},
            "publicKey": "synthetic-secret",
            "encrypted": b"synthetic-secret",
            "future_unknown_secret": {"nested": "synthetic-secret"},
            "raw": SimpleNamespace(decoded=SimpleNamespace(portnum=6),
                                   secret="synthetic-secret"),
        }

    def test_all_admin_payload_copies_and_unknown_fields_are_removed(self):
        packet = self.packet()
        safe = packet_for_persistence(packet)
        encoded = json.dumps(safe, allow_nan=False)
        self.assertNotIn("synthetic-secret", encoded)
        self.assertNotIn("publicKey", encoded)
        self.assertNotIn("raw", safe)
        self.assertNotIn("encrypted", safe)
        self.assertNotIn("future_unknown_secret", safe)
        self.assertEqual(safe["decoded"], {"portnum": "ADMIN_APP", "requestId": 41,
                                           "wantResponse": False})
        self.assertTrue(safe["_adminPayloadRedacted"])

    def test_original_is_preserved_for_other_pubsub_subscribers(self):
        packet = self.packet()
        original_decoded = packet["decoded"]
        original_raw = packet["raw"]
        before = copy.deepcopy(packet)
        safe = packet_for_persistence(packet)
        self.assertEqual(packet, before)
        self.assertIs(packet["decoded"], original_decoded)
        self.assertIs(packet["raw"], original_raw)
        safe["decoded"]["requestId"] = 99
        safe["id"] = 12
        self.assertEqual(packet["decoded"]["requestId"], 41)
        self.assertEqual(packet["id"], 70)

    def test_safe_rf_envelope_and_zero_values_survive(self):
        packet = self.packet()
        safe = packet_for_persistence(packet)
        for field in ("id", "from", "to", "fromId", "toId", "channel", "rxTime",
                      "rxSnr", "rxRssi", "hopStart", "hopLimit", "pkiEncrypted",
                      "transportMechanism", "_collectorReceiverId",
                      "_collectorObservationType"):
            self.assertEqual(safe[field], packet[field], field)
        self.assertEqual(safe["channel"], 0)
        self.assertEqual(safe["rxSnr"], 0.0)

    def test_all_standard_admin_markers_are_detected(self):
        variants = [
            {"decoded": {"portnum": 6, "payload": "synthetic-secret"}},
            {"decoded": {"portnum": "6", "payload": "synthetic-secret"}},
            {"decoded": {"admin": {"newCredential": "synthetic-secret"}}},
            {"portnum": "ADMIN_APP", "payload": "synthetic-secret"},
            {"raw": SimpleNamespace(decoded=SimpleNamespace(portnum=6),
                                    secret="synthetic-secret")},
            {"raw": {"decoded": {"portnum": 6, "payload": "synthetic-secret"}}},
            {"decoded": {"portnum": "TEXT_MESSAGE_APP", "text": "synthetic-secret"},
             "raw": SimpleNamespace(decoded=SimpleNamespace(portnum=6))},
        ]
        for packet in variants:
            with self.subTest(packet=packet):
                self.assertTrue(is_admin_packet(packet))
                safe = packet_for_persistence(packet)
                self.assertNotIn("synthetic-secret", json.dumps(safe))
                self.assertEqual(safe["decoded"]["portnum"], "ADMIN_APP")

    def test_nested_secrets_cannot_hide_in_allowlisted_envelope_fields(self):
        packet = self.packet()
        for field in ("id", "from", "to", "rxTime", "rxSnr", "rxRssi",
                      "fromId", "pkiEncrypted", "transportMechanism", "priority",
                      "_collectorReceiverId", "_collectorObservationType"):
            packet[field] = {"unexpected": "synthetic-secret"}
        packet["decoded"].update(requestId={"secret": "synthetic-secret"},
                                 replyId=["synthetic-secret"],
                                 wantResponse="synthetic-secret")
        safe = packet_for_persistence(packet)
        self.assertNotIn("synthetic-secret", json.dumps(safe))
        self.assertNotIn("requestId", safe["decoded"])
        self.assertNotIn("id", safe)
        self.assertNotIn("rxSnr", safe)

    def test_nonfinite_invalid_and_free_text_values_are_not_serialized(self):
        packet = self.packet()
        packet.update(rxSnr=float("nan"), rxRssi=float("inf"), id=True,
                      to=-1, **{"from": 2**32},
                      fromId="synthetic-secret", priority="synthetic-secret",
                      transportMechanism="synthetic-secret")
        safe = packet_for_persistence(packet)
        for field in ("rxSnr", "rxRssi", "id", "to", "from", "fromId",
                      "priority", "transportMechanism"):
            self.assertNotIn(field, safe)
        json.dumps(safe, allow_nan=False)

    def test_extremely_large_numeric_inputs_fail_closed(self):
        packet = self.packet()
        packet.update(rxSnr=10**1000, rxRssi=-(10**1000))
        safe = packet_for_persistence(packet)
        self.assertNotIn("rxSnr", safe)
        self.assertNotIn("rxRssi", safe)
        json.dumps(safe, allow_nan=False)

    def test_repeated_sanitization_is_idempotent(self):
        safe = packet_for_persistence(self.packet())
        self.assertEqual(packet_for_persistence(safe), safe)

    def test_normal_packets_are_untouched_without_extra_copy(self):
        packets = [
            {"decoded": {"portnum": "TEXT_MESSAGE_APP", "text": "hello"},
             "raw": SimpleNamespace(decoded=SimpleNamespace(portnum=1))},
            {"decoded": {"portnum": "TELEMETRY_APP",
                         "telemetry": {"deviceMetrics": {"batteryLevel": 0}}}},
            {"decoded": {"portnum": "POSITION_APP",
                         "position": {"latitudeI": 0, "longitudeI": 0}}},
            {"encrypted": b"ordinary-opaque-data"}, {}, None,
        ]
        for packet in packets:
            with self.subTest(packet=packet):
                self.assertFalse(is_admin_packet(packet))
                self.assertIs(packet_for_persistence(packet), packet)


if __name__ == "__main__":
    unittest.main()
