import re

SURVEY_RE = re.compile(r"^survey\d+$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,150}$")


def valid_survey(s):
    return isinstance(s, str) and bool(SURVEY_RE.match(s))


def valid_name(s):
    return isinstance(s, str) and bool(NAME_RE.match(s))


def hidden_dir(name):
    """Leftovers / internal folders that must never be listed as segments."""
    return name.startswith(("old_", ".")) or name.endswith(".__webp_tmp")


def rec_of(seg, recs_by_len):
    """Recording owning a segment: longest recording stem equal to / prefixing the segment name."""
    for r in recs_by_len:
        if seg == r or seg.startswith(r + "_"):
            return r
    return seg
