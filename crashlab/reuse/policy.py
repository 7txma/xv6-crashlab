"""Decisions for one physical slot. No event provenance is available to this code."""


def allocate(generation, cursor, tags, retired):
    """First safe tag in round-robin order, or None to start a drain."""
    for distance in range(tags):
        candidate = (cursor + distance) % tags
        if (generation, candidate) not in retired:
            return candidate
    return None


def admit(active, reply):
    """A successful wire notification can release exactly one outstanding call."""
    return active is not None and active == reply


def retire(retired, active):
    """A duplicate may follow success as well as cancellation."""
    return retired | {active}
