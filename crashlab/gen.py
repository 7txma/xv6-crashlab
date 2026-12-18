"""Workload generation: hand-picked seeds, bounded-exhaustive, seeded random.

A tiny namespace model keeps only dependency-valid operations (no write to a
missing file, no rmdir of a non-empty directory, ...), so every generated
script exercises real file-system updates.
"""
import random

FILES = ('a', 'b', 'd/a')
DIRS = ('d', 'd/e')
WRITE_SIZES = (100, 3000, 14000)   # inside a block; one transaction; multi-transaction + indirect
APPEND_SIZES = (600, 5000)

# Operation sequences chosen by hand, including the seven stage-four cases.
SEEDS = [
    'c:a',
    'c:a,w:a:24:1',
    'c:a,u:a',
    'c:a,w:a:24:1,u:a',
    'm:d',
    'm:d,u:d',
    'c:a,w:a:14000:1',
    'c:a,w:a:5000:1,t:a,w:a:3000:2',
    'c:a,l:a:b,u:a,w:b:2000:1',
    'm:d,c:d/a,w:d/a:3000:1,u:d/a,u:d',
    'c:a,w:a:14000:1,u:a,c:b,w:b:14000:2',
    'c:a,w:a:5000:1,m:d,l:a:d/b,u:a,t:d/b',
    'm:d,m:d/e,c:d/a,a:d/a:5000:1,a:d/a:5000:2,u:d/e',
]


class Model:
    """Namespace state: path -> inode id for files, None for directories."""

    def __init__(self):
        self.entries = {}
        self.sizes = {}
        self.next = 0

    def copy(self):
        other = Model()
        other.entries, other.sizes, other.next = dict(self.entries), dict(self.sizes), self.next
        return other

    def parent_ok(self, path):
        return '/' not in path or self.entries.get(path.rsplit('/', 1)[0], 0) is None

    def choices(self):
        """All valid next operations as (token, effect) pairs."""
        out = []
        for path in FILES:
            if path not in self.entries:
                if self.parent_ok(path):
                    out.append((f'c:{path}', ('create', path)))
                    for src in FILES:
                        if src in self.entries and src != path:
                            out.append((f'l:{src}:{path}', ('link', src, path)))
            else:
                size = self.sizes[self.entries[path]]
                for n in WRITE_SIZES:
                    out.append((f'w:{path}:{n}', ('write', path, max(size, n))))
                for n in APPEND_SIZES:
                    if size + n <= 60000:
                        out.append((f'a:{path}:{n}', ('write', path, size + n)))
                if size:
                    out.append((f't:{path}', ('write', path, 0)))
                out.append((f'u:{path}', ('unlink', path)))
        for path in DIRS:
            if path not in self.entries:
                if self.parent_ok(path):
                    out.append((f'm:{path}', ('mkdir', path)))
            elif not any(p.startswith(path + '/') for p in self.entries):
                out.append((f'u:{path}', ('unlink', path)))
        return out

    def apply(self, effect):
        kind = effect[0]
        if kind == 'create':
            self.entries[effect[1]] = self.next
            self.sizes[self.next] = 0
            self.next += 1
        elif kind == 'link':
            self.entries[effect[2]] = self.entries[effect[1]]
        elif kind == 'write':
            self.sizes[self.entries[effect[1]]] = effect[2]
        elif kind == 'mkdir':
            self.entries[effect[1]] = None
        elif kind == 'unlink':
            del self.entries[effect[1]]


def render(tokens):
    """Attach a per-operation pattern seed to data-writing operations."""
    return ','.join(f'{t}:{i + 1}' if t[0] in 'wa' else t for i, t in enumerate(tokens))


def exhaustive(length):
    """Every valid sequence of exactly *length* operations."""
    def walk(model, tokens):
        if len(tokens) == length:
            yield render(tokens)
            return
        for token, effect in model.choices():
            nxt = model.copy()
            nxt.apply(effect)
            yield from walk(nxt, tokens + [token])
    yield from walk(Model(), [])


def randomized(count, seed, low=4, high=7, limit=88):
    """*count* distinct random valid sequences with a fixed seed."""
    rng = random.Random(seed)
    seen, out = set(), []
    while len(out) < count:
        model, tokens = Model(), []
        for _ in range(rng.randint(low, high)):
            token, effect = rng.choice(model.choices())
            if len(render(tokens + [token])) > limit:
                break
            model.apply(effect)
            tokens.append(token)
        script = render(tokens)
        if len(tokens) >= low and script not in seen:
            seen.add(script)
            out.append(script)
    return out
