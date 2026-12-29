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
    r"(?:Display\s*Port(?:[ -]?Alt(?: Mode)?)?|DP[ -]?Alt(?: Mode)?)"
    r"(?:\s+\d\.\d[a-z]?)?(?(paren)\s*\))",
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


def video_port_kinds(text: str, *, presence_only: bool = False) -> set[str]:
    """Compare connector kinds; only a designated presence list may omit quantities."""
    kinds: set[str] = set()
    for token in text.split("|"):
        token = token.strip().replace("®", "").replace("™", "")
        if "alt" not in token.casefold():
            # Resolution/version annotations ("1x HDMI 2.1 (4K 60Hz)") are
            # not part of the connector kind (mirrors video_port_counts).
            token = " ".join(re.sub(r"\([^)]*\)", " ", token).split())
        if not token:
            continue
        match = _VIDEO.fullmatch(token)
        if match and (not presence_only or not (match["count"] or match["version"])):
            kinds.add(re.sub(r"\s+", "", match["kind"]).casefold().rstrip("s"))
        elif not presence_only and _USB_VIDEO.fullmatch(token):
            kinds.add("usb-c")
        elif re.fullmatch(r"usb[ -](?:type[ -])?c", token, re.I):
            kinds.add("usb-c")
        else:
            return set()
    return kinds


def _kind_key(kind: str) -> str:
    key = re.sub(r"\s+", "", kind).casefold().rstrip("s")
    return {"d-sub": "vga", "dvi-d": "dvi", "dvi-i": "dvi"}.get(key, key)


def video_port_counts(text: str) -> dict[str, int | None] | None:
    """Per-kind explicit counts (None when a token states no count).

    Repeated tokens for one kind ADD up ("1x HDMI 2.0 | 2x HDMI 2.1" is
    three HDMI ports); an unstated count anywhere makes that kind's total
    unknown (None), never a silent last-token-wins."""
    counts: dict[str, int | None] = {}

    def add(kind: str, count: int | None) -> None:
        if kind not in counts:
            counts[kind] = count
            return
        current = counts[kind]
        counts[kind] = current + count if current is not None and count is not None else None

    for token in re.split(r"[|,]", text):
        token = token.strip().replace("®", "").replace("™", "")
        if not token:
            continue
        if "alt" not in token.casefold():
            # Resolution/version annotations ("1x HDMI 2.1 (4K 60Hz)") ride
            # along with the connector; they are not part of the count claim.
            token = " ".join(re.sub(r"\([^)]*\)", " ", token).split())
            if not token:
                continue
        if "thunderbolt" in token.casefold():
            match = re.match(r"(\d+)\s*x\s*", token, re.I)
            add("usb-c", int(match[1]) if match else None)
            continue
        if token.casefold() == "dp":
            add("displayport", None)
            continue
        match = _VIDEO.fullmatch(token)
        if match:
            add(_kind_key(match["kind"]), int(match["count"]) if match["count"] else None)
            continue
        if _USB_VIDEO.fullmatch(token):
            match = re.match(r"(\d+)\s*x\s*", token, re.I)
            add("usb-c", int(match[1]) if match else None)
            continue
        if re.fullmatch(r"usb[ -](?:type[ -])?c", token, re.I):
            add("usb-c", None)
            continue
        return None
    return counts or None


def same_port_list(field: str, left: str, right: str) -> bool:
    """Reorder complete lists while retaining counts, speeds and port roles."""
    def canonical(part: str) -> str | None:
        if field == "onboard_video":
            match = _VIDEO.fullmatch(part)
            if match:
                return _video_label(match).casefold()
            usb = _USB_VIDEO.fullmatch(part)
            if usb:
                # Every recognized USB-C alt-mode spelling is one port kind;
                # returning the verbatim token forked equivalent lists.
                count = usb["count"]
                label = "usb type-c (displayport alt mode)"
                return f"{count} x {label}" if count else label
            return None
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
    # rear I/O or network features supplies no internal storage evidence —
    # and neither does empty or unrelated text: positive evidence required.
    if _PERIPHERAL.search(text):
        return False
    return _storage_link(text) is not None


def internal_storage_ports(entries: list[str]) -> list[str]:
    """A mixed system I/O table does not make USB, display or LAN internal storage."""
    internal = [entry for entry in entries if not _PERIPHERAL.search(entry)]
    if any(_INTERNAL_STORAGE.search(entry) or _storage_link(entry) for entry in internal):
        return internal
    return entries


def gpu_bus(text: str) -> str | None:
    host, card = _HOST.search(text), _CARD.search(text)
    if host and card:
        return f"Host {host[0]} | Internal {card[0]}"
    match = host or card
    return match[0] if match else None


_M2_FORM = re.compile(r"(?<![\w.])m\.2(?:[ -]*(22\d{2,3}))?(?![\w.])", re.I)
_INCH_FORM = re.compile(r'"?(1\.8|2\.5|3\.5)(?:"|[ -]?inch)?', re.I)
_NVME = re.compile(r"\bnvme(?:\s+(\d\.\d[a-z]?))?\b", re.I)
_STORAGE_PCIE = re.compile(
    r"pci(?:[ -]?e|\s+express)(?:\s*(?:gen\s*)?([1-7])(?:\.0)?)?"
    r"(?:\s+(single port))?(?:\s*x(1|2|4|8|16)(?:\s+lanes?)?)?", re.I)
_STORAGE_SATA = re.compile(r"sata\s*(?:(iii|ii|i|[1-3])\s*)?(6(?:\.0)?\s*gb(?:ps|/s))?", re.I)


def _storage_link(value: str) -> dict[str, str] | None:
    """Parse only complete, single-interface descriptions; refuse leftovers."""
    cleaned = (value.casefold().replace("×", "x").replace("gb/s", "gbps")
               .replace("serial ata", "sata").replace("®", "").replace("™", "")
               .replace("”", "").replace("’", ""))
    cleaned = re.sub(r"/\s*[\d.]+(?=\s|$)", "", cleaned)
    base = " ".join(re.sub(r"[,:()/]", " ", cleaned).split())
    if re.fullmatch(r"u\.?2", base):
        return {"form": "u.2"}
    if re.fullmatch(r"u\.?3", base):
        return {"form": "u.3"}
    variants = [base,
                re.sub(r"^\s*\d+\s*x\s*", "", base),
                re.sub(r"\([^)]*\)", " ", base),
                re.sub(r"\b(?:1\.8|2\.5|3\.5)\s*(?:inch|in|\"|”|’)?\b", " ", base),
                re.sub(r"\b(?:1\.8|2\.5|3\.5)\s*(?:inch|in|\"|”|’)?\b", " ",
                       re.sub(r"\([^)]*\)", " ", base))]
    for text in variants:
        parsed = _storage_link_text(" ".join(text.split()))
        if parsed is not None:
            return parsed
    return None


def _storage_link_text(text: str) -> dict[str, str] | None:
    facts: dict[str, str] = {}
    form = _M2_FORM.search(text)
    if form is not None:
        facts["form"] = "m2"
        if form[1]:
            facts["size"] = form[1]
        text = _M2_FORM.sub(" ", text, count=1)
    nvme = _NVME.search(text)
    if nvme is not None:
        facts["bus"] = "pcie"
        if nvme[1]:
            facts["protocol_version"] = nvme[1]
        text = _NVME.sub(" ", text, count=1)
    text = " ".join(text.split())
    if not text:
        return facts or None
    if pcie := _STORAGE_PCIE.fullmatch(text):
        facts["bus"] = "pcie"
        for metric, value in zip(("generation", "port_mode", "lanes"), pcie.groups()):
            if value:
                facts[metric] = value
        return facts
    if not nvme and (sata := _STORAGE_SATA.fullmatch(text)):
        facts["bus"] = "sata"
        if sata[1]:
            version = sata[1]
            facts["generation"] = {"i": "1", "ii": "2", "iii": "3"}.get(version, version[0])
        elif sata[2]:
            facts["generation"] = "3"
        return facts
    return None


def compatible_storage_description(field: str, left: str, right: str) -> bool:
    """Form, bus, lane count and NVMe protocol version are separate facts."""
    if field == "interface":
        a, b = _storage_link(left), _storage_link(right)
        if a is not None and b is not None:
            return all(a[key] == b[key] for key in a.keys() & b.keys())
        # Dual-mode drives state both links ("PCIe 4.0 x4 / PCIe 5.0 x2"):
        # compatible when every mode of the shorter list agrees with a
        # mode of the longer one. Generations are never equated.
        def modes(value: str) -> list[dict[str, str]] | None:
            parsed = [_storage_link(part.strip())
                      for part in re.split(r"\s+/\s+", value) if part.strip()]
            if not parsed or any(part is None for part in parsed):
                return None
            return [part for part in parsed if part is not None]

        left_modes, right_modes = modes(left), modes(right)
        if left_modes is None or right_modes is None:
            return False
        small, large = ((left_modes, right_modes) if len(left_modes) <= len(right_modes)
                        else (right_modes, left_modes))
        return all(any(all(mode[key] == other[key] for key in mode.keys() & other.keys())
                       for other in large)
                   for mode in small)
    left, right = left.strip(), right.strip()
    m2_left, m2_right = _M2_FORM.fullmatch(left), _M2_FORM.fullmatch(right)
    if m2_left and m2_right:
        return not m2_left[1] or not m2_right[1] or m2_left[1] == m2_right[1]
    inch_left, inch_right = _INCH_FORM.fullmatch(left), _INCH_FORM.fullmatch(right)
    return bool(inch_left and inch_right and inch_left[1] == inch_right[1])


def _expand_storage_entries(values) -> list:
    expanded = []
    for value in values:
        if isinstance(value, str):
            expanded.extend(part.strip().rstrip(".")
                            for part in re.split(r"\s+and\s+", value) if part.strip())
        else:
            expanded.append(value)
    return expanded


def compatible_board_storage(left, right) -> bool:
    """Compare full lists of named interface roles without hiding missing entries."""
    if not isinstance(left, list) or not isinstance(right, list):
        return False
    left, right = _expand_storage_entries(left), _expand_storage_entries(right)
    if not left or len(left) != len(right):
        return False
    first = [_storage_link(token) if isinstance(token, str) else None for token in left]
    second = [_storage_link(token) if isinstance(token, str) else None for token in right]
    used: set[int] = set()
    for source in first:
        if source is None:
            return False
        matches = []
        for index, target in enumerate(second):
            if target is None:
                continue
            shared = source.keys() & target.keys()
            if shared & {"bus", "form"} and all(source[key] == target[key] for key in shared):
                matches.append(index)
        if len(matches) != 1 or matches[0] in used:
            return False
        used.add(matches[0])
    return True


_STORAGE_KIND_SUMMARY = {"m.2 pcie": {"m.2", "pcie"}, "m.2": {"m.2"}, "sata3": {"sata"}, "sata": {"sata"},
                         "sata iii": {"sata"}, "sata 6gb/s": {"sata"}}


def _storage_kind_summary(summary: list, detail: list) -> bool:
    """['M.2 PCIe', 'SATA3'] only names the kinds a counted list spells out."""
    kinds = [_STORAGE_KIND_SUMMARY.get(" ".join(str(token).casefold().split())) for token in summary]
    if not kinds or None in kinds:
        return False
    text = " | ".join(str(token) for token in detail).casefold()
    stated = {kind for kind, pattern in (("m.2", r"\bm\.?2|\bm2[a-z]?_"), ("sata", r"\bsata"),
                                         ("pcie", r"\bpci")) if re.search(pattern, text)}
    return set().union(*kinds) <= stated


def board_storage_subset(left, right) -> bool:
    """Every entry of the shorter storage list pairs uniquely into the longer."""
    if not isinstance(left, list) or not isinstance(right, list):
        return False
    if _storage_kind_summary(left, right) or _storage_kind_summary(right, left):
        return True
    left, right = _expand_storage_entries(left), _expand_storage_entries(right)
    if not left or not right:
        return False
    small, large = (left, right) if len(left) <= len(right) else (right, left)

    def norm(value) -> str:
        return " ".join(str(value).casefold().split())

    def link(token):
        if not isinstance(token, str):
            return None
        # Board feature lists annotate slot counts in parentheses
        # ("M.2 PCIe 5.0 (3)"); the count is not part of the interface claim.
        return _storage_link(re.sub(r"\s*\(\d+\)\s*$", "", token))

    small_links = [link(token) for token in small]
    large_links = [link(token) for token in large]
    candidates: list[list[tuple[tuple[int, int, int], int]]] = []
    for index, source in enumerate(small_links):
        options: list[tuple[tuple[int, int, int], int]] = []
        for target_index, target in enumerate(large_links):
            if norm(small[index]) == norm(large[target_index]):
                options.append(((99, 1, 1), target_index))
                continue
            if source is None or target is None:
                continue
            shared = source.keys() & target.keys()
            if shared & {"bus", "form"} and all(source[key] == target[key] for key in shared):
                # A form-bearing entry ("M.2 PCIe") pairs with the large
                # list's form entry ("M.2") ahead of its bus-only entries
                # ("NVMe", "PCI Express 4.0") when it must choose.
                options.append(((len(shared), 1 if "form" in shared else 0, 0), target_index))
        if not options:
            return False
        candidates.append(options)
    # Existential matching: each small entry needs one unused compatible
    # large entry. Resolve the most constrained entries first (exact matches
    # ahead of loose ones) instead of failing on a tie between large entries
    # that both satisfy the small entry ("M.2 PCIe" against separate Gen4
    # and Gen5 M.2 rows).
    def _priority(options):
        best = max(score for score, _ in options)
        return (len(options), tuple(-part for part in best))

    used: set[int] = set()
    for options in sorted(candidates, key=_priority):
        free = [(score, index) for score, index in options if index not in used]
        if not free:
            return False
        best = max(score for score, _ in free)
        used.add(min(index for score, index in free if score == best))
    return True


_USB_FACET = re.compile(
    r"(?:(\d+)\s*x\s*)?usb\s*(?:(\d{1,3}(?:\.\d+)?)\s*gbps|([234](?:\.\d)?))?"
    r"(?:\s+gen\s*(1|2x2|2))?(?:\s*[(-]?\s*(?:type[ -]?)?([ac])\)?)?"
    r"(?:\s*x(\d+))?", re.I)
_USB_RATES = {"2": {0.48}, "2.0": {0.48}, "3": {5, 10, 20}, "3.0": {5}, "3.1": {5, 10}, "3.2": {5, 10, 20},
              "4": {20, 40, 80}, "4.0": {20, 40, 80}}


def _usb_facet(text: str) -> tuple[str | None, str | None, set[float], str | None] | None:
    match = _USB_FACET.fullmatch(text.strip().lower())
    if not match:
        return None
    count, rate, version, gen, connector, trailing_count = match.groups()
    if count and trailing_count:
        return None
    if version is not None and version not in _USB_RATES:
        return None
    if gen and (not version or version not in {"3.1", "3.2"} or (version == "3.1" and gen == "2x2")):
        return None
    if not any((rate, version, connector)):
        return None
    rates = {float(rate)} if rate else set(_USB_RATES.get(version or "", ()))
    if gen:
        rates = {float({"1": 5, "2": 10, "2x2": 20}[gen])}
    return count or trailing_count, connector, rates, version[0] if version else None


def _usb_facet_list(value) -> list[tuple] | None:
    """Parse every token of a USB list; refuse tokens it cannot read."""
    if isinstance(value, str):
        tokens = re.split(r"[|,]", value)
    elif isinstance(value, list):
        tokens = value
    else:
        return None
    facets = []
    for token in tokens:
        if not isinstance(token, str):
            return None
        text = (token.strip().casefold().replace("®", "").replace("™", "")
                .rstrip(".").strip())
        if not text or re.fullmatch(r"usb(?:\s*x\d+)?", text):
            # A bare "USB x1" states a count with no speed or connector; it
            # is a no-claim token, not evidence against a fuller list.
            continue
        if "usb" not in text and "thunderbolt" not in text and re.fullmatch(
                r"(?:earphone|headphone|microphone|mic|audio)[\w /-]*", text):
            continue
        # Rear-panel prose may bundle neighbours with the USB facet
        # ("HDMI / USB Type-C", "HDMI and USB Type-C."); keep only the
        # segments that actually claim a USB port.
        segments = [segment.strip() for segment in re.split(r"\s+and\s+|/", text)]
        usb_segments = [segment for segment in segments
                        if "usb" in segment or "thunderbolt" in segment]
        if not usb_segments:
            return None
        for segment in usb_segments:
            if "thunderbolt" in segment:
                facets.append((None, "c", {40.0}, "4" if "4" in segment else None))
                continue
            bare = re.fullmatch(r"usb\s*(5|10|20|40|80)", segment)
            if bare:
                facets.append((None, None, {float(bare[1])}, None))
                continue
            facet = _usb_facet(re.sub(r"\(\s*\d+(?:\.\d+)?\s*gbps\s*\)", "", segment, flags=re.I))
            if facet is None:
                return None
            count, connector, rates, version = facet
            if version == "4" and connector is None:
                connector = "c"
            facets.append((count, connector, rates, version))
    # An empty list means every token was a no-claim token (bare USB or
    # audio); None means a real USB claim could not be read at all.
    return facets


def _usb_facet_matches(wanted: tuple, available: tuple) -> bool:
    count, connector, rates, _version = wanted
    q, c, r, _v = available
    return ((not count or not q or q == count)
            and (not connector or not c or c == connector)
            and (not rates or not r or bool(rates & r))
            and ((connector and c) or (rates and r)
                 # "USB 10Gbps" beside "USB-C": one names only the speed, the
                 # other only the plug, so nothing crosses.
                 or (rates and not connector and c and not r) or (connector and not rates and r and not c)))


def usb_facets_compatible(left, right) -> bool:
    """One list may state only part of the other's ports (a summary beside a
    full rear-panel list); crossing speed or connector claims still conflict."""
    first, second = _usb_facet_list(left), _usb_facet_list(right)
    if first is None or second is None:
        return False
    if not first or not second:
        # One side claims only bare USB counts: nothing crosses.
        return True
    return (all(any(_usb_facet_matches(wanted, facet) for facet in second) for wanted in first)
            or all(any(_usb_facet_matches(wanted, facet) for facet in first) for wanted in second))


def includes_usb_facets(selected, facets) -> bool:
    """Positive builder facets may omit ports, connectors, counts or speeds."""
    # Parse through _usb_facet_list (not _usb_facet alone) so Thunderbolt
    # spellings parse on the selected side too ("Thunderbolt 4" provides a
    # USB-C facet).
    available = _usb_facet_list(selected) or []
    wanted_list = _usb_facet_list(facets)
    if not wanted_list:
        return False
    for wanted in wanted_list:
        count, connector, rates, version = wanted
        if not any((not count or not q or q == count) and (not connector or not c or c == connector)
                   and (not rates or not r or bool(rates & r)) and (not version or not v or v == version)
                   and ((connector and c) or (rates and r)) for q, c, r, v in available):
            return False
    return True


_SLOT_WIDTH = re.compile(r"(?:pcie?|pci[ -]?e(?:xpress)?)\s*(?P<gen>[2-5]\.0)?\s*x(?P<width>1|4|8|16)\b", re.I)


def same_slot_widths(left: str, right: str) -> bool:
    """Two slot lists naming the same PCIe widths with no crossing generation.

    One shop annotates ("PCIe 4.0 x16 | PCIe 3.0 x1"), another counts ("1x PCI
    Express x16 slot ... 2x PCI Express x1 slots, supporting PCIe 3.0").
    """
    def slots(value: str) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for match in _SLOT_WIDTH.finditer(value):
            out.setdefault(match["width"], set()).update({match["gen"]} - {None})
        return out

    first, second = slots(left), slots(right)
    return bool(first) and first.keys() == second.keys() and all(
        not first[width] or not second[width] or first[width] & second[width] for width in first)
