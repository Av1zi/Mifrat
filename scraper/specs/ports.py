"""Typed comparison and extraction for motherboard and GPU port descriptions."""

from __future__ import annotations

import re

_VIDEO = re.compile(
    r"(?<![\w.])(?:(?P<count>\d{1,2})\s*[x×]\s*)?"
    r"(?P<kind>Display\s*Ports?|HDMI|DVI-[DI]|DVI|D-?Sub|VGA)"
    r"(?![\w-])(?:\s+(?P<version>\d\.\d[a-z]?)(?![\w.]))?", re.I)
_USB_VIDEO = re.compile(
    r"(?<![\w.])(?:(?P<count>\d{1,2})\s*[x×]\s*)?"
    r"(?:USB[ -]?(?:4\s+)?(?:Type[ -]?)?C|USB4\s+Type[ -]?C|Type[ -]?C)"
    r"\s*(?P<paren>\(\s*)?(?:(?:with|supports?|עם)\s+)?"
    r"(?:Display\s*Port|DP[ -]?Alt(?: Mode)?)(?:\s+\d\.\d[a-z]?)?(?(paren)\s*\))",
    re.I)
_EXPANSION = re.compile(
    r"(?:\d{1,2}\s*[x×]\s*)?PCIe(?:\s+\d\.\d)?\s+x\d+(?:\s+slots?)?"
    r"(?:,?\s+mode\s+x\d+)?|Trusted Platform Module \(TPM\)", re.I)
_HOST = re.compile(r"\b(Thunderbolt(?:\s+[345])?|USB[ -]?4|OCuLink)\b", re.I)
_CARD = re.compile(r"\bPCI(?:[ -]?e|\s+Express)\s*[\d.]*\s*x\d+\b", re.I)
_INTERNAL_STORAGE = re.compile(r"\b(?:M\.?2|U\.?2|m?SATA\w*|NVMe|SlimSAS|IDE|eMMC|SAS)\b", re.I)
_PERIPHERAL = re.compile(
    r"\b(?:HDMI|Display\s*Ports?|DVI(?:-[DI])?|VGA|USB[\w-]*|Thunderbolt|"
    r"Ethernet|LAN|GbE|Wi[ -]?Fi|Bluetooth|RJ-45|Audio)\b", re.I)


def _video_label(match: re.Match) -> str:
    kind = match.group("kind")
    key = re.sub(r"\s+", "", kind).casefold().rstrip("s")
    label = {"displayport": "DisplayPort", "dsub": "D-Sub", "d-sub": "D-Sub"}.get(key, kind.upper())
    return " ".join(x for x in (f"{match['count']} x" if match["count"] else "",
                                label, match["version"] or "") if x)


def video_outputs(text: str) -> list[str]:
    # Remove the full Alt Mode expression before looking for dedicated DP.
    alt_mode = list(_USB_VIDEO.finditer(text))
    standalone = _USB_VIDEO.sub(" ", text)
    matches = list(_VIDEO.finditer(standalone))
    order = {"displayport": 0, "displayports": 0, "hdmi": 1, "dvi": 2, "vga": 3}
    matches.sort(key=lambda m: order.get(re.sub(r"\s+", "", m["kind"]).casefold(), 4))
    out = [_video_label(match) for match in matches]
    out += [f"{match['count']} x USB Type-C (DisplayPort Alt Mode)" if match["count"]
            else "USB Type-C (DisplayPort Alt Mode)" for match in alt_mode]
    return out


def same_port_list(field: str, left: str, right: str) -> bool:
    """Reorder complete lists while retaining counts, speeds and port roles."""
    def canonical(part: str) -> str | None:
        if field == "onboard_video":
            match = _VIDEO.fullmatch(part)
            if match:
                return _video_label(match).casefold()
            return part if _USB_VIDEO.fullmatch(part) else None
        return part if _EXPANSION.fullmatch(part) else None

    def signature(value: str) -> list[str] | None:
        ports = []
        for part in value.split("|"):
            port = canonical(" ".join(part.casefold().split()))
            if not port:
                return None
            ports.append(port)
        return sorted(ports)

    first = signature(left)
    return first is not None and first == signature(right)


def has_board_storage_interface(text: str) -> bool:
    if _INTERNAL_STORAGE.search(text):
        return True
    # A dedicated plain PCIe storage claim can be incomplete. A list of
    # rear I/O or network features supplies no internal storage evidence.
    return not _PERIPHERAL.search(text)


def gpu_bus(text: str) -> str | None:
    host, card = _HOST.search(text), _CARD.search(text)
    if host and card:
        return f"Host {host[0]} | Internal {card[0]}"
    match = host or card
    return match[0] if match else None
