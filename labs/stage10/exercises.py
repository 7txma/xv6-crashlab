"""Reference solutions for the self-contained lab."""


def overlay(writes, cut, lost):
    """Discard the missing writes before applying last-writer-wins."""
    image = {}
    for i, (block, raw) in enumerate(writes[:cut], 1):
        if i not in lost:
            image[block] = raw
    return image


def difference(expected, actual, block_size):
    if len(expected) != len(actual) or block_size <= 0:
        raise ValueError('expected equal lengths and a positive block size')
    counts = [0] * ((len(expected)+block_size-1) // block_size)
    first = None
    for i, (a, b) in enumerate(zip(expected, actual)):
        if a != b:
            if first is None:
                first = i
            counts[i // block_size] += 1
    return first, counts


def probes():
    return (('submit', 'cancel', 'submit', 'old:0:0'),
            ('submit', 'reset', 'submit', 'old:0:0'))
