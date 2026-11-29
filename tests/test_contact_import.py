"""Offline contact-link validation tests. Synthetic contacts only."""
import base64
import hashlib
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "source"))
from meshtastic.protobuf import admin_pb2
from contact_import import contact_preview, parse_contact_url


def contact():
    value = admin_pb2.SharedContact(node_num=0x1234ABCD)
    value.user.id = "!1234abcd"
    value.user.long_name = "Garden Relay"
    value.user.short_name = "GRDN"
    value.user.public_key = bytes(range(32))
    value.user.hw_model = 4
    value.user.role = 0
    return value


def url(value=None, raw=None, padded=False):
    raw = raw if raw is not None else (value if value is not None else contact()).SerializeToString()
    encoded = base64.urlsafe_b64encode(raw).decode("ascii")
    return "https://meshtastic.org/v/#" + (encoded if padded else encoded.rstrip("="))


class ContactImportTests(unittest.TestCase):
    def test_valid_padded_and_unpadded(self):
        for padded in (False, True):
            with self.subTest(padded=padded):
                parsed = parse_contact_url(url(padded=padded))
                self.assertEqual(parsed.node_num, 0x1234ABCD)
                self.assertEqual(parsed.user.id, "!1234abcd")
                self.assertEqual(parsed.user.public_key, bytes(range(32)))

    def test_valid_unicode_names_use_utf8_limits(self):
        value = contact();value.user.long_name = "Järéd 📡";value.user.short_name = "📡"
        self.assertEqual(parse_contact_url(url(value)).user.short_name, "📡")

    def test_accepts_paste_whitespace_and_path_without_trailing_slash(self):
        value = "  " + url().replace("/v/#", "/v#") + "  "
        self.assertEqual(parse_contact_url(value).user.id, "!1234abcd")

    def test_canonicalizes_absent_or_uppercase_id(self):
        for identity in ("", "!1234ABCD"):
            value = contact();value.user.id = identity
            self.assertEqual(parse_contact_url(url(value)).user.id, "!1234abcd")

    def test_strips_trust_block_mac_and_unknown_fields(self):
        value = contact();value.should_ignore = True;value.manually_verified = True
        value.user.macaddr = b"ABCDEF"
        raw = value.SerializeToString() + b"\xa0\x06\x01"
        parsed = parse_contact_url(url(raw=raw))
        self.assertFalse(parsed.should_ignore)
        self.assertFalse(parsed.manually_verified)
        self.assertEqual(parsed.user.macaddr, b"")
        self.assertEqual(parsed.SerializeToString(), contact().SerializeToString())

    def test_preserves_optional_messaging_flag_presence(self):
        for flag in (None, False, True):
            value = contact()
            if flag is not None:value.user.is_unmessagable = flag
            parsed = parse_contact_url(url(value))
            self.assertEqual(parsed.user.HasField("is_unmessagable"), flag is not None)
            if flag is not None:self.assertEqual(parsed.user.is_unmessagable, flag)

    def test_preview_fingerprint_without_exposing_key(self):
        value = contact();preview = contact_preview(value)
        expected = hashlib.sha256(value.user.public_key).hexdigest()
        self.assertEqual(preview["public_key_fingerprint"].replace(" ", ""), expected)
        self.assertTrue(preview["has_public_key"])
        self.assertEqual(preview["hardware"], "TBEAM")
        self.assertEqual(preview["role"], "CLIENT")
        self.assertEqual(set(preview), {"node_id", "long_name", "short_name", "public_key_fingerprint", "has_public_key", "hardware", "role"})

    def test_no_key_contact_has_no_fingerprint(self):
        value = contact();value.user.public_key = b""
        preview = contact_preview(parse_contact_url(url(value)))
        self.assertFalse(preview["has_public_key"])
        self.assertEqual(preview["public_key_fingerprint"], "")

    def test_preview_does_not_mutate_supplied_contact(self):
        value = contact();value.should_ignore = True;value.manually_verified = True
        original = value.SerializeToString();contact_preview(value)
        self.assertEqual(value.SerializeToString(), original)

    def test_rejects_wrong_scheme_authority_path_or_query(self):
        good = url()
        invalid = [
            good.replace("https:", "http:"),
            good.replace("meshtastic.org", "evil.example"),
            good.replace("meshtastic.org", "meshtastic.org.evil.example"),
            good.replace("meshtastic.org", "www.meshtastic.org"),
            good.replace("meshtastic.org", "user@meshtastic.org"),
            good.replace("meshtastic.org", "meshtastic.org:443"),
            good.replace("/v/#", "/e/#"), good.replace("/v/#", "/v/?#"),
            good.replace("/v/#", "/v/?x=1#"), good.replace("/v/#", "/V/#"),
            good.replace("/v/#", "/v/../v/#"),
            good.replace("meshtastic.org", "meshtastic.org\\evil.example"),
            "https://[invalid/v/#abcd",
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):parse_contact_url(value)

    def test_channel_link_error_is_specific(self):
        with self.assertRaisesRegex(ValueError, "channel link"):
            parse_contact_url(url().replace("/v/", "/e/"))

    def test_rejects_missing_and_bad_encoded_payload(self):
        prefix = "https://meshtastic.org/v/#"
        for fragment in ("", "A", "abcd+", "abcd/", "abcd%3D", "abcd==", "AA=A", "AA===", "AB", "!", "AA\nAA", "AA AA"):
            with self.subTest(fragment=fragment):
                with self.assertRaises(ValueError):parse_contact_url(prefix + fragment)

    def test_rejects_malformed_protobuf_and_missing_user(self):
        for raw in (b"\x12\x80", b"\xff", b"", b"\x08\x04"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):parse_contact_url(url(raw=raw))

    def test_rejects_oversize_url_and_decoded_payload(self):
        for value in ("a" * 4097, url(raw=b"a" * 1025)):
            with self.assertRaises(ValueError):parse_contact_url(value)

    def test_rejects_non_strings(self):
        for value in (None, 123, {}, [], b"https://meshtastic.org/v/#AA"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):parse_contact_url(value)

    def test_rejects_reserved_node_numbers(self):
        for number in (0, 1, 2, 3, 0xFFFFFFFF):
            value = contact();value.node_num = number;value.user.id = ""
            with self.subTest(number=number):
                with self.assertRaises(ValueError):parse_contact_url(url(value))

    def test_rejects_mismatched_or_malformed_node_id(self):
        for identity in ("!1234abce", "1234abcd", "!1234abc", "!1234abcd ", "!1234abcz"):
            value = contact();value.user.id = identity
            with self.subTest(identity=identity):
                with self.assertRaises(ValueError):parse_contact_url(url(value))

    def test_rejects_invalid_public_keys(self):
        for key in (b"x", b"x" * 31, b"x" * 33, bytes(32)):
            value = contact();value.user.public_key = key
            with self.subTest(length=len(key)):
                with self.assertRaises(ValueError):parse_contact_url(url(value))

    def test_rejects_empty_oversize_or_control_names(self):
        for field, value in (("long_name", ""), ("long_name", "  "), ("long_name", "a" * 40), ("long_name", "é" * 20), ("long_name", "A\nB"), ("long_name", "A\x00B"), ("long_name", "A\u202eB"), ("short_name", ""), ("short_name", "12345"), ("short_name", "📡x")):
            candidate = contact();setattr(candidate.user, field, value)
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValueError):parse_contact_url(url(candidate))

    def test_rejects_unknown_enum_values(self):
        for field in ("hw_model", "role"):
            value = contact();setattr(value.user, field, 1000000)
            with self.subTest(field=field):
                with self.assertRaises(ValueError):parse_contact_url(url(value))

    def test_errors_do_not_reflect_untrusted_url(self):
        marker = "PRIVATE_SECRET_SENTINEL"
        with self.assertRaises(ValueError) as raised:
            parse_contact_url("https://evil.example/" + marker)
        self.assertNotIn(marker, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
