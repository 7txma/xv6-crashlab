"""Reference answers for the I/O resource reuse lab."""


def can_lose(sites, keep, cut, lost):
    """Crash just after W_cut, before its following FLUSH. Ordinals start at 1."""
    durable = max((w for w, site in sites.items() if w < cut and keep[site] == '1'),
                  default=0)
    return bool(lost) and all(durable < w <= cut for w in lost)


def classify(slot, generation, attempt, current_generation, active):
    """Read-only admission check. The caller publishes each accepted result once."""
    if generation != current_generation:
        return 'stale-generation'
    if active is None or active.number != attempt or slot not in active.members:
        return 'stale-attempt'
    if slot in active.results:
        return 'duplicate'
    return 'accept'
