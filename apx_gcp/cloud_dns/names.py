"""Names and values as Cloud DNS holds them: absolute names with a closing dot, TXT values as quoted strings."""

from __future__ import annotations

import re

from action_platform.domain_provider import DomainProviderError

TYPES = ("A", "AAAA", "CNAME", "TXT")
APEX = "@"
CHUNK = 255
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL)
ESCAPED = re.compile(r"\\(\d{3}|.)", re.DOTALL)


def absolute(name: str) -> str:
    return f"{name.strip().strip('.').lower()}."


def record_name(zone: str, name: str) -> str:
    """The absolute name of `name`, which is relative to `zone`, absolute, or `@` for the apex."""
    root = absolute(zone)

    if name.strip().strip(".") in ("", APEX):
        return root

    found = absolute(name)

    if found == root or found.endswith(f".{root}"):
        return found

    if name.strip().endswith("."):
        raise DomainProviderError(f"{name.strip()} is not in the zone {zone}")

    return f"{found}{root}"


def relative(zone: str, name: str) -> str:
    """`name` as the platform shows it: relative to `zone`, `@` for the apex."""
    found = absolute(name).removesuffix(absolute(zone)).rstrip(".")

    return found or APEX


def record_type(type: str) -> str:
    found = type.strip().upper()

    if found not in TYPES:
        raise DomainProviderError(
            f"gcp-dns writes {', '.join(TYPES)} records, not {type!r}"
        )

    return found


def encoded(type: str, content: str) -> str:
    """`content` as the `rrdata` of a record of `type`."""
    if type == "CNAME":
        return absolute(content)

    if type != "TXT":
        return content.strip()

    data = content.encode("utf-8")
    chunks = [data[at : at + CHUNK] for at in range(0, len(data), CHUNK)] or [b""]

    return " ".join(f'"{escaped(chunk)}"' for chunk in chunks)


def decoded(type: str, rrdata: str) -> str:
    """What `encoded` was given, from the `rrdata` Google answers."""
    if type == "CNAME":
        return rrdata.rstrip(".")

    if type != "TXT":
        return rrdata

    found = QUOTED.findall(rrdata)

    if not found:
        return rrdata

    return b"".join(unescaped(part) for part in found).decode("utf-8", "replace")


def escaped(chunk: bytes) -> str:
    """Printable ASCII as it is, a quote or a backslash after a backslash, any other byte as `\\DDD`."""
    return "".join(
        f"\\{chr(byte)}"
        if byte in b'"\\'
        else chr(byte)
        if 32 <= byte < 127
        else f"\\{byte:03d}"
        for byte in chunk
    )


def unescaped(text: str) -> bytes:
    parts = ESCAPED.split(text)
    found = parts[0].encode("utf-8")

    for code, rest in zip(parts[1::2], parts[2::2]):
        numeric = code.isdigit() and len(code) == 3 and int(code) < 256
        found += bytes([int(code)]) if numeric else code.encode("utf-8")
        found += rest.encode("utf-8")

    return found
