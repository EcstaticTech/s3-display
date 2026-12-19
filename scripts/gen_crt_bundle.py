"""Generate an ESP-IDF x509_crt_bundle C header (flash-resident) from certifi.

Matches the binary format expected by Arduino-ESP32 2.0.14's
WiFiClientSecure::setCACertBundle() / esp_crt_bundle.c:
  uint16_t num_certs (big-endian)
  For each cert sorted lexicographically by raw DER subject bytes:
    uint16_t name_len (big-endian)
    uint16_t key_len  (big-endian)
    uint8_t  name[name_len]  (raw DER X.509 Name TLV)
    uint8_t  key[key_len]    (raw DER SubjectPublicKeyInfo TLV)
"""

from __future__ import annotations

import argparse
import base64
import re
import struct
import sys
from pathlib import Path

PEM_BLOCK_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----",
    re.DOTALL,
)


def _read_tlv(data: bytes, offset: int) -> tuple[int, int, int, int]:
    """Return (tag, header_len, value_len, total_end) for one ASN.1 DER TLV."""
    if offset >= len(data):
        raise ValueError("Unexpected end of DER data")
    tag = data[offset]
    pos = offset + 1
    if pos >= len(data):
        raise ValueError("Truncated DER length")
    first = data[pos]
    pos += 1
    if first < 0x80:
        length = first
    elif first == 0x80:
        raise ValueError("Indefinite DER length not supported")
    else:
        num_bytes = first & 0x7F
        if pos + num_bytes > len(data):
            raise ValueError("Truncated long-form DER length")
        length = int.from_bytes(data[pos : pos + num_bytes], "big")
        pos += num_bytes
    end = pos + length
    if end > len(data):
        raise ValueError("DER element exceeds buffer")
    return tag, pos - offset, length, end


def extract_subject_and_spki(der: bytes) -> tuple[bytes, bytes]:
    """Extract raw DER (subject, SubjectPublicKeyInfo) from an X.509 certificate."""
    tag, hdr, _, cert_end = _read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Certificate is not a SEQUENCE")
    tbs_offset = hdr
    tag, tbs_hdr, _, tbs_end = _read_tlv(der, tbs_offset)
    if tag != 0x30:
        raise ValueError("TBSCertificate is not a SEQUENCE")

    pos = tbs_offset + tbs_hdr
    # Optional explicit version [0] (tag 0xA0)
    if pos < tbs_end and der[pos] == 0xA0:
        _, _, _, pos = _read_tlv(der, pos)

    # serialNumber (INTEGER)
    _, _, _, pos = _read_tlv(der, pos)
    # signature (AlgorithmIdentifier)
    _, _, _, pos = _read_tlv(der, pos)
    # issuer (Name)
    _, _, _, pos = _read_tlv(der, pos)
    # validity (Validity)
    _, _, _, pos = _read_tlv(der, pos)

    # subject (Name)
    subj_start = pos
    tag, _, _, subj_end = _read_tlv(der, pos)
    if tag != 0x30:
        raise ValueError("Subject is not a SEQUENCE")
    subject = der[subj_start:subj_end]
    pos = subj_end

    # subjectPublicKeyInfo (SubjectPublicKeyInfo)
    spki_start = pos
    tag, _, _, spki_end = _read_tlv(der, pos)
    if tag != 0x30:
        raise ValueError("SubjectPublicKeyInfo is not a SEQUENCE")
    spki = der[spki_start:spki_end]

    if subj_end > tbs_end or spki_end > tbs_end or tbs_end > cert_end:
        raise ValueError("Malformed certificate boundaries")
    return subject, spki


def build_bundle_bytes(pem_path: Path) -> tuple[bytes, int]:
    text = pem_path.read_text(encoding="ascii", errors="ignore")
    entries: list[tuple[bytes, bytes]] = []
    for match in PEM_BLOCK_RE.finditer(text):
        b64 = re.sub(r"\s+", "", match.group(1))
        der = base64.b64decode(b64)
        subject, spki = extract_subject_and_spki(der)
        entries.append((subject, spki))

    if not entries:
        raise RuntimeError(f"No certificates parsed from {pem_path}")

    # Deduplicate by subject name, keeping the last seen entry, then sort by subject DER
    # (esp_crt_bundle.c uses binary search with memcmp on subject bytes).
    by_subject: dict[bytes, bytes] = {}
    for subject, spki in entries:
        by_subject[subject] = spki
    sorted_entries = sorted(by_subject.items(), key=lambda item: item[0])

    out = bytearray()
    out.extend(struct.pack(">H", len(sorted_entries)))
    for subject, spki in sorted_entries:
        if len(subject) > 0xFFFF or len(spki) > 0xFFFF:
            raise ValueError("Certificate field exceeds uint16_t length")
        out.extend(struct.pack(">HH", len(subject), len(spki)))
        out.extend(subject)
        out.extend(spki)
    return bytes(out), len(sorted_entries)


def write_header(out_path: Path, bundle: bytes, cert_count: int) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "#pragma once",
        "#include <stddef.h>",
        "#include <stdint.h>",
        "",
        f"// Generated from certifi root store ({cert_count} certs, {len(bundle)} bytes in flash).",
        f"static constexpr size_t X509_CRT_BUNDLE_COUNT = {cert_count};",
        f"static constexpr size_t X509_CRT_BUNDLE_SIZE = {len(bundle)};",
        "alignas(4) static const uint8_t X509_CRT_BUNDLE[] PROGMEM = {",
    ]
    for i in range(0, len(bundle), 16):
        chunk = ", ".join(f"0x{b:02x}" for b in bundle[i : i + 16])
        lines.append(f"  {chunk},")
    lines.append("};")
    lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pem", help="Path to CA PEM file (defaults to certifi.where())")
    parser.add_argument("--out", required=True, help="Output C header path")
    args = parser.parse_args()

    if args.pem:
        pem_path = Path(args.pem)
    else:
        try:
            import certifi
        except ImportError as exc:
            raise SystemExit(
                "certifi is required to generate the X.509 root CA bundle. "
                "Install it with: pip install certifi"
            ) from exc
        pem_path = Path(certifi.where())

    if not pem_path.is_file():
        raise SystemExit(f"CA PEM file not found: {pem_path}")

    bundle, count = build_bundle_bytes(pem_path)
    out_path = Path(args.out)
    write_header(out_path, bundle, count)
    print(f"Generated {out_path} ({count} certs, {len(bundle):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
