#!/usr/bin/env python3
"""CrashLab　用自己实现的判据解释磁盘与通知，Python 3.10+。"""
import argparse
import base64
import gzip
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from crashlab.fsmodel import BSIZE, Layout, fsck  # noqa: E402
from crashlab.trace import Trace  # noqa: E402
from crashlab.reuse.exhaust import World, dispatch, explore  # noqa: E402
from crashlab.reuse.protocol import MATCHERS, POLICIES  # noqa: E402
import exercises  # noqa: E402

DATA = HERE / 'data'


def sha(raw):
    return sha256(raw).hexdigest()


def load(case):
    doc = json.loads((DATA / 'observations.json').read_text(encoding='utf-8'))
    for name, wanted in doc['sha256'].items():
        if name not in ('base.img.gz', 'b0-r2-12.json.gz') or sha((DATA / name).read_bytes()) != wanted:
            raise ValueError(f'{name} 输入校验失败')
    layout = Layout(gzip.decompress((DATA / 'base.img.gz').read_bytes()))
    trace = Trace.load(DATA / 'b0-r2-12.json.gz')
    sample = doc['samples'][case]
    for item in sample['streams']:
        blob = base64.b64decode(item['base64'], validate=True)
        if len(blob) != item['size'] or sha(blob) != item['file_sha256']:
            raise ValueError(f"{case} {item['id']} 字节流校验失败")
    return sample, layout, trace


def reference(script):
    data = bytearray()
    for op in script.split(','):
        if op.startswith('a:d/a:'):
            _, _, n, seed = op.split(':')
            data.extend((int(seed)*37 + j*11 + (j >> 8)*5 + 1) % 256 for j in range(int(n)))
    return bytes(data)


def extract(layout, overlay):
    found = {}
    image = layout.materialize(layout.recover(overlay))
    state = fsck(layout, image, on_file=lambda name, payload: found.update({name: payload}))
    return state, found['d/a']


def compare_disks(case):
    sample, layout, trace = load(case)
    w = sample['clear']
    writes = [event[1:] for event in trace.ev if event[0] == 'W']
    streams = {r['input_sha256']: r for r in sample['streams']}
    result = []
    # Only two quiet states bracket the cut in this trace.
    pos = next(i for i, p in enumerate(trace.quiet)
               if sum(e[0] == 'W' for e in trace.ev[:p]) == w)
    legal = []
    for index in (pos, pos+1):
        count = sum(e[0] == 'W' for e in trace.ev[:trace.quiet[index]])
        state, _ = extract(layout, dict(writes[:count]))
        legal.append(state)
    for title, cut, lost in [('正常', w+1, set()), ('暂停', w, {w}), ('提前', w+1, {w})]:
        image = exercises.overlay(writes, cut, lost)
        key = sha(layout.materialize(image))
        if key not in streams:
            raise ValueError(f'{title}分支无法对应唯一输入。检查练习 1 的覆盖顺序和丢写编号。')
        item = streams.pop(key)
        state, content = extract(layout, image)
        actual = base64.b64decode(item['base64'])
        if content != actual:
            raise ValueError(f"{item['id']} 预测内容与客户机读取不符")
        expected = reference(trace.script)[:len(actual)]
        first, blocks = exercises.difference(expected, actual, BSIZE)
        result.append(dict(id=item['id'], path=title, size=len(actual), first=first,
                           per_block=blocks, legal=state in legal,
                           legal_sizes=sorted({s['d/a'][1] for s in legal})))
    return result


def signatures(tests):
    """Run the submitted stimuli on four controllers, with no special case for names."""
    if len(tests) != 2:
        raise ValueError('需要两条时序')
    result = {}
    for rule in MATCHERS:
        bits = ''
        for events in tests:
            if not 2 <= len(events) <= 8 or not events[-1].startswith('old:'):
                raise ValueError('每条 2 至 8 步，最后一条必须是能送达的旧通知')
            world = World()
            for event in events[:-1]:
                if event not in ('submit', 'cancel', 'reset', 'good'):
                    raise ValueError('准备阶段事件不合规')
                world = dispatch(world, event, rule, 2).after
            if world.port.active is None:
                raise ValueError('探针没有当前请求')
            bit = dispatch(world, events[-1], rule, 2).decision.accepted
            bits += str(int(bit))
        result[rule] = bits
    return result


def challenge(seed):
    """Generate a new, valid probe after the student implements the protocol."""
    rng = Random(seed)
    tags = rng.randrange(2, 5)
    turns = rng.randint(1, tags)
    events = []
    for _ in range(turns):
        events += ['submit', rng.choice(['cancel', 'good'])]
    events += ['reset'] * rng.randint(0, 2)
    events += ['submit', 'tick', 'old:0:' + str(rng.randrange(turns)), 'drained', 'good']
    return tags, events


def play(rule, tags, events):
    world = World()
    for i, event in enumerate(events, 1):
        step = dispatch(world, event, rule, tags)
        world = step.after
        print(f'{i:02} {event:10} {step.decision.action:11} 在途 {world.port.active}　'
              f'等待 {world.port.draining}　隔离 {sorted(world.port.retired)}')
        if step.wrong:
            print('误收旧通知，本时序停止。')
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest='op', required=True)
    for name in ('observe', 'investigate'):
        sub = command.add_parser(name)
        sub.add_argument('case', choices=('A', 'B'))
        if name == 'observe':
            sub.add_argument('--offset', type=int)
    trace = command.add_parser('trace')
    trace.add_argument('--rule', choices=POLICIES, default='guard')
    trace.add_argument('--tags', type=int, choices=range(1, 5), default=2)
    trace.add_argument('events', nargs='*')
    task = command.add_parser('challenge')
    task.add_argument('seed', type=int)
    task.add_argument('--run', action='store_true')
    command.add_parser('probes')
    command.add_parser('check')
    a = parser.parse_args()
    try:
        if a.op == 'check':
            tests = unittest.defaultTestLoader.discover(str(HERE / 'tests'))
            result = unittest.TextTestRunner(verbosity=2).run(tests)
            return int(not result.wasSuccessful() or not result.testsRun)
        if a.op == 'observe':
            record, _, trace = load(a.case)
            print(f"{a.case}　W{record['clear']}　{trace.script}")
            for r in record['streams']:
                print(r['id'], r['size'], '字节，启动', r['boot'], '结构', r['fsck'])
                if a.offset is not None:
                    if not 0 <= a.offset < r['size']:
                        raise ValueError('偏移越界')
                    raw = base64.b64decode(r['base64'])
                    print('  ', raw[a.offset:a.offset+16].hex(' '))
        if a.op == 'investigate':
            print(json.dumps(compare_disks(a.case), indent=2, ensure_ascii=False))
        if a.op == 'probes':
            print(signatures(exercises.probes()))
        if a.op == 'trace':
            if a.events:
                play(a.rule, a.tags, a.events)
            else:
                print(json.dumps(explore(a.rule, a.tags), indent=2))
        if a.op == 'challenge':
            tags, events = challenge(a.seed)
            print('每代编号数', tags, '　时序', ' '.join(events))
            if a.run:
                for rule in ('both', 'guard'):
                    print(rule)
                    play(rule, tags, events)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    if sys.platform == 'win32':
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding='utf-8')
    raise SystemExit(main())
