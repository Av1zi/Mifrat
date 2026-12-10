"""Extract explicitly labelled CPU and memory metrics from vendor cells."""

from __future__ import annotations

import re

_CORE = r"(?:performance|efficient|efficiency)(?:[ -]+cores?)?|[pe][ -]cores?"
_SCOPE = re.compile(r"\b(?P<core>" + _CORE + r")\b", re.I)
_FREQUENCY = r"(\d+(?:[.,]\d+)?)\s*GHz"
_RANGE = _FREQUENCY + r"\s*[-–~]\s*" + _FREQUENCY
_PREFIX_RANGE = re.compile(r"\b(?P<core>" + _CORE + r")\s*:?\s*" + _RANGE, re.I)
_SUFFIX_RANGE = re.compile(_RANGE + r"\s*ליבות\s+(?P<core>" + _CORE + r")\b", re.I)
_NAMED = re.compile(
    r"\b(?P<label>(?:(?P<core>" + _CORE + r")\s+)?"
    r"(?:base(?:\s+(?:clock|frequency))?|(?:max(?:imum)?\s+)?turbo(?:\s+frequency)?))"
    r"\s*:?\s*" + _FREQUENCY, re.I)
_THREAD_SPLIT = re.compile(r"\b(?P<core>" + _CORE + r")\s*:?\s*(?P<count>\d{1,3})\b(?![.,]\d)", re.I)
_PROFILE = re.compile(r"\b(?:XMP|EXPO|tested|rated|JEDEC|SPD)\b", re.I)
_RATED = {"xmp", "expo", "tested", "rated"}
_PROFILE_RATE = re.compile(r"(?<![\d.])(\d{3,5})\s*(?:MT/s|MHz)\b|\bDDR[345]-(\d{3,5})\b", re.I)
_PROFILE_VOLTAGE = re.compile(r"(?<![\d.])(\d[.,]\d+)\s*V\b", re.I)


def _core_type(label: str) -> str:
    return "performance_core" if label.casefold().startswith("p") else "efficient_core"


def thread_groups(value: str) -> dict[str, int] | None:
    """A hybrid thread row must state both counts to supply a total."""
    if not _SCOPE.search(value):
        return None
    groups: dict[str, int] = {}
    for match in _THREAD_SPLIT.finditer(value):
        name, count = _core_type(match["core"]), int(match["count"])
        if name in groups and groups[name] != count:
            return {}
        groups[name] = count
    return groups if groups.keys() == {"performance_core", "efficient_core"} else {}


def hybrid_clocks(value: str) -> dict[str, float] | None:
    """Keep P-core, E-core and chip-level rates in separate evidence slots."""
    if not _SCOPE.search(value):
        return None
    scoped: dict[str, float] = {}
    spans: list[tuple[int, int]] = []
    for pattern in (_SUFFIX_RANGE, _PREFIX_RANGE):
        for match in pattern.finditer(value):
            if any(start < match.end() and match.start() < end for start, end in spans):
                continue
            first, last = ([part for part in match.groups()[0:2]] if pattern is _SUFFIX_RANGE
                           else list(match.groups()[1:3]))
            core = _core_type(match["core"])
            scoped[core + "_base"] = float(first.replace(",", "."))
            scoped[core + "_turbo"] = float(last.replace(",", "."))
            spans.append(match.span())
    for match in _NAMED.finditer(value):
        # A named clock inside an already-read range span is the same number
        # twice; and a named claim that contradicts a range-stated base must
        # not silently overwrite it (mixing "base 2.5" from one statement
        # with "turbo 5.0" from another invents a pair nobody stated). The
        # explicit range evidence, read first, wins each slot.
        if any(start < match.end() and match.start() < end for start, end in spans):
            continue
        core = _core_type(match["core"]) if match["core"] else "overall"
        role = "base" if "base" in match["label"].casefold() else "turbo"
        scoped.setdefault(core + "_" + role,
                          float(match.groups()[-1].replace(",", ".")))
    return scoped


def memory_profiles(field: str, label: str, raw: str) -> tuple[dict, str | None] | None:
    """Rated entries and JEDEC/SPD entries are separate source observations."""
    label_profile = _PROFILE.search(label)
    if not _PROFILE.search(raw) and not label_profile:
        return None
    pattern = _PROFILE_RATE if field == "speed_mhz" else _PROFILE_VOLTAGE
    profiles: dict[str, list[str]] = {}
    for clause in re.split(r"[;|\n]+", raw):
        markers = list(_PROFILE.finditer(clause))
        matches = list(pattern.finditer(clause))
        if not matches and field == "voltage_v":
            # A voltage-labelled row can omit V (for example "1.35 XMP").
            stripped = _PROFILE.sub("", clause).strip(" :()")
            if re.fullmatch(r"[012][.,]\d+", stripped):
                names = {m[0].casefold() for m in markers} or ({label_profile[0].casefold()} if label_profile else set())
                for name in sorted(names):
                    profiles.setdefault(name, []).append(stripped.replace(",", "."))
            continue
        names = {m[0].casefold() for m in markers}
        values = [next(part for part in match.groups() if part is not None).replace(",", ".")
                  for match in matches]
        if len(values) == 1 and names and (names <= _RATED or names.isdisjoint(_RATED)):
            for name in sorted(names):
                profiles.setdefault(name, []).extend(values)
            continue
        if not markers:
            if label_profile:
                profiles.setdefault(label_profile[0].casefold(), []).extend(values)
            continue
        # Adjacent profile clauses can omit separators. Preserve their order
        # only when every measurement sits on the same side of its own label.
        if len(markers) == len(matches):
            prefix = all(marker.end() <= match.start()
                         and (i + 1 == len(markers) or match.end() <= markers[i + 1].start())
                         for i, (marker, match) in enumerate(zip(markers, matches)))
            suffix = all(match.end() <= marker.start()
                         and (i + 1 == len(matches) or marker.end() <= matches[i + 1].start())
                         for i, (marker, match) in enumerate(zip(markers, matches)))
            if prefix or suffix:
                for marker, value in zip(markers, values):
                    profiles.setdefault(marker[0].casefold(), []).append(value)
    rated = {value for name, values in profiles.items() if name in _RATED for value in values}
    return profiles, next(iter(rated)) if len(rated) == 1 else None
