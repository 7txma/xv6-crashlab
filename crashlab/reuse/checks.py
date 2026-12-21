"""Strict evidence decoding and field-level diagnostics, independent of presentation."""
from hashlib import sha256
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = ROOT / 'docs/validation/stage8-20261218'
ARCHIVE = ROOT / 'docs/validation/stage10-reuse'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def read_bytes(path, maximum=8 << 20):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), f'{path.name}: expected a regular file')
    require(path.stat().st_size <= maximum, f'{path.name}: unexpectedly large file')
    return path.read_bytes()


def decode(blob, name):
    def unique(pairs):
        mapping = {}
        for key, value in pairs:
            require(key not in mapping, f'duplicate key {key!r}')
            mapping[key] = value
        return mapping

    def invalid(token):
        raise ValueError(f'invalid number {token}')

    def finite(token):
        n = float(token)
        return n if math.isfinite(n) else invalid(token)

    try:
        return json.loads(blob.decode('utf-8'), object_pairs_hook=unique,
                          parse_constant=invalid, parse_float=finite)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'{name}: {exc}') from exc


def compare(expected, found, where):
    """Compare typed JSON, including order of arrays. True must not equal 1."""
    require(type(expected) is type(found), f'{where}: expected {type(expected).__name__}, '
            f'found {type(found).__name__}')
    if isinstance(expected, dict):
        for key, value in expected.items():
            require(key in found, f'{where}.{key}: missing field')
            compare(value, found[key], f'{where}.{key}')
        extra = found.keys() - expected.keys()
        if extra:
            raise ValueError(f'{where}: unexpected fields {sorted(extra)}')
    elif isinstance(expected, list):
        for i, (a, b) in enumerate(zip(expected, found)):
            compare(a, b, f'{where}[{i}]')
        require(len(expected) == len(found), f'{where}: expected {len(expected)} records, '
                f'found {len(found)}')
    elif isinstance(expected, bytes) and expected != found:
        at = next((i for i, (a, b) in enumerate(zip(expected, found)) if a != b),
                  min(len(expected), len(found)))
        raise ValueError(f'{where}: mismatch at byte {at}, lengths {len(expected)}/{len(found)}')
    elif expected != found:
        raise ValueError(f'{where}: expected {repr(expected)[:110]}, found {repr(found)[:110]}')


def json_text(obj, *, pretty=False):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False,
                      indent=2 if pretty else None, separators=None if pretty else (',', ':')) + '\n'


def write(path, data):
    path.write_text(data, encoding='utf-8', newline='\n')
