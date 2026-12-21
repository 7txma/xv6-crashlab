"""Decode the new raw serial evidence. No process or guest is started here."""
import base64
import binascii
from collections import Counter
import re

from ..trace import parse_events
from .checks import compare, digest, require
from .records import describe_read, field

MARKER = b'CL_RECOVERY_DONE\n'
READ = 'cat d/a;echo CL_READ_DONE'
END = rb'CL_READ_DONE\r?\n\$ $'
CAPTURE = 'capture-v1.json'
FORMAT = 'crashlab.serial.v1'


def encode(data):
    return base64.b64encode(data).decode('ascii')


def unbase64(text, name):
    try:
        data = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError(f'{name}: invalid base64') from exc
    require(encode(data) == text, f'{name}: non-canonical base64')
    return data


def read_payload(log, label):
    command = b'$ ' + READ.encode('ascii') + b'\n'
    require(log.count(command) == 1, label + ': missing or ambiguous echoed command')
    end = re.search(END, log)
    require(end is not None, label + ': no read terminator')
    return log[log.index(command) + len(command):end.start()]


def interpret(disk, mode, log, label):
    """Parse all recovery writes, including values, even for subsequent panics."""
    prefix = log
    if mode == 'reads':
        prefix = log.partition(b'$ ')[0]
    require(b'xv6 kernel is booting' in prefix, label + ': absent boot banner')
    try:
        events = parse_events(prefix)
    except ValueError as exc:
        raise ValueError(f'{label}: invalid trace') from exc
    require(all(e[0] == 'W' for e in events) and prefix.count(b'CL_W ') == len(events),
            label + ': incomplete or unexpected event')
    compare(len(disk.writes), len(events), label + '.writes.length')
    for i, ((block, raw), (_, actual, data)) in enumerate(zip(disk.writes, events)):
        compare(block, actual, f'{label}.writes[{i}].block')
        require(data == raw, f'{label}.writes[{i}].data: block {block} differs')
    if mode == 'recovery':
        require(log.endswith(MARKER) and b'panic:' not in log and b'$ ' not in log,
                label + ': missed recovery checkpoint')
        return 'recovered'
    if mode == 'reads':
        read_payload(log, label)
        return 'read'
    require(mode == 'boot', label + ': unknown mode')
    if re.search(rb'\npanic: [^\r\n]+\r?\n\Z', log):
        require(disk.kind == 'structural' and disk.path == 'early',
                label + ': unexpected panic')
        return 'panic'
    require(log.endswith(b'$ ') and b'panic:' not in log, label + ': missing shell prompt')
    return 'shell'


def groups(experiment):
    disks = experiment.disks + experiment.stopped
    return {'recovery': disks, 'boot': disks, 'reads': experiment.read_cases}


def check_capture(experiment, capture, prior, name=CAPTURE):
    """Verify observations against images and prior reports, not against cached flags."""
    kernels = field(capture, 'kernels', dict, name)
    for mode in ('boot', 'recovery'):
        code = field(kernels, mode, str, name + '.kernels')
        require(re.fullmatch('[0-9a-f]{64}', code), f'{name}.kernels.{mode}: invalid digest')
    compare(['boot', 'recovery'], sorted(kernels), name + '.kernels')
    qemu = field(capture, 'qemu', str, name)
    require(qemu.startswith('QEMU emulator version '), name + '.qemu: missing version')
    expected = dict(format=FORMAT, qemu=qemu, kernels=kernels)
    counts, extra, files, reasons = {}, {}, [], Counter()
    for mode, disks in groups(experiment).items():
        rows = field(capture, mode, list, name)
        compare(len(disks), len(rows), f'{name}.{mode}.length')
        counts[mode] = Counter()
        extra[mode] = Counter()
        for i, (d, row) in enumerate(zip(disks, rows)):
            label = f'{name}.{mode}[{i}]'
            serial = field(row, 'serial', str, label)
            log = unbase64(serial, label + '.serial')
            outcome = interpret(d, mode, log, label)
            if mode == 'reads':
                raw = read_payload(log, label)
                compare(d.content, raw, label + '.payload')
                compare(prior['reads.json'][i], describe_read(experiment, d, raw), label + '.read')
                files.append(raw)
            else:
                if d.path == 'durable_stop':
                    compare('shell' if mode == 'boot' else 'recovered', outcome, label + '.outcome')
                    extra[mode][outcome] += 1
                else:
                    old = prior[mode + '.json']['observations'][i]
                    compare(old['outcome'], outcome, label + '.outcome')
                if outcome == 'panic':
                    reason = log.rsplit(b'panic: ', 1)[1].strip().decode('ascii')
                    reasons[reason] += 1
            compare(dict(**d.identity(), serial=serial, outcome=outcome, actual_sha256=d.expected_sha256),
                    row, label)
            counts[mode][outcome] += 1
        expected[mode] = rows
    compare(expected, capture, name)
    summary = dict(format=FORMAT, qemu=qemu, kernels=kernels, panic_reasons=dict(reasons),
                   durable_stop={k: dict(v) for k, v in extra.items() if v},
                   counts={k: dict(v) for k, v in counts.items()}, guest_bytes=sum(map(len, files)))
    return summary, files
