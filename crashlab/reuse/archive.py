"""Read-only evidence replay. Never follow document-supplied paths or run a VM."""
from dataclasses import dataclass
from pathlib import Path

from .campaign import PROTOCOL, campaign
from .checks import ARCHIVE, SEED_DIR, compare, decode, digest, json_text, read_bytes, require
from .formal import FORMAL, check_spin
from .gate import GATE, check_gate
from .lineage import lineages
from .powercut import POWERCUT, check_powercut
from .records import ORIGINALS, check_legacy
from .serial import CAPTURE, check_capture
from .storage import Experiment, compute, seed_files

FILES = (*ORIGINALS, PROTOCOL, CAPTURE, GATE, POWERCUT, FORMAL)
MANIFEST = 'manifest.json'
# A release pin prevents silent refresh of both data and local checksums.
# It binds this edition; it cannot authenticate the party who produced it.
PIN = 'e4d08fa435ccf78d9591db4e313eba51d05ae99d1155c9e230c325af7fd953a1'


@dataclass
class Evidence:
    model: Experiment
    history: dict
    protocol: dict
    serial: dict
    files: list[bytes]
    gate: dict
    powercut: dict
    formal: dict
    hashes: dict
    lineage: dict
    records: dict


def sha_files(folder, names):
    return {name: digest(read_bytes(folder / name)) for name in names}


def observation_hashes(docs):
    # Allow changes to banners or metadata outside the interpreted stream
    # to be located to the run even when the interpreted protocol is identical.
    return {name: {key: [digest(json_text(r).encode()) for r in docs[name][key]] for key in keys}
            for name, keys in [(GATE, ['runs']), (POWERCUT, ['runs']), (FORMAL, ['runs']),
                               (CAPTURE, ['recovery', 'boot', 'reads'])]}


def release_manifest(directory):
    """Construct a candidate pin for a *new* release. Never used to set expectations."""
    docs = {n: decode(read_bytes(directory / n), n) for n in FILES}
    metadata = {}
    for name in ('boot.json', 'recovery.json'):
        doc = docs[name]
        metadata[name] = dict(qemu=doc['qemu'], kernel_sha256=doc['kernel_sha256'],
                              panic={str(i): digest(r['error'].encode('utf-8'))
                                     for i, r in enumerate(doc['observations']) if 'error' in r})
    return dict(format='crashlab.release.v1', seeds=sha_files(SEED_DIR, seed_files()),
                files=sha_files(directory, FILES), metadata=metadata, runs=observation_hashes(docs))


def inputs(directory=ARCHIVE):
    directory = Path(directory)
    require(directory.is_dir() and not directory.is_symlink(), f'{directory.name}: expected directory')
    expected = {*FILES, MANIFEST}
    found = {p.name for p in directory.iterdir()}
    require(found == expected, f'{directory.name}.members: missing {sorted(expected-found)}, '
            f'unexpected {sorted(found-expected)}')
    manifest = read_bytes(directory / MANIFEST)
    compare(PIN, digest(manifest), MANIFEST + '.sha256')
    pin = decode(manifest, MANIFEST)
    compare(pin['seeds'], sha_files(SEED_DIR, seed_files()), 'stage8')
    blobs = {n: read_bytes(directory / n) for n in FILES}
    docs = {n: decode(b, n) for n, b in blobs.items()}
    return docs, pin, {n: digest(b) for n, b in blobs.items()}


def replay(directory=ARCHIVE):
    docs, pin, hashes = inputs(directory)
    model = compute()
    history = check_legacy(model, docs, pin['metadata'])
    protocol = campaign(model)
    compare(protocol, docs[PROTOCOL], PROTOCOL)
    serial, files = check_capture(model, docs[CAPTURE], docs)
    gate = check_gate(model, docs[GATE])
    powercut = check_powercut(model, docs[POWERCUT], docs)
    formal = check_spin(docs[FORMAL])
    # Prefer an exact record/field error to a generic checksum failure.
    compare(pin['runs'], observation_hashes(docs), 'records')
    compare(pin['files'], hashes, 'file_sha256')
    lineage = dict(lineages(model, files))
    return Evidence(model, history, protocol, serial, files, gate, powercut, formal,
                    hashes, lineage, docs)
