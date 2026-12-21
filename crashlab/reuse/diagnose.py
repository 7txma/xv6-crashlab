"""Synthesize binary release tests and a minimax adaptive diagnostic tree."""
from functools import lru_cache
from itertools import combinations

from .checks import require
from .protocol import POLICIES


def probes(cases):
    """One bit: had the marked call released the slot by this event, yes or no?"""
    choices = {}
    for case, trials in cases.items():
        sample = trials[POLICIES[0]]
        for i in range(sample['target'], len(sample['steps'])):
            bits = ''.join('1' if trials[p]['steps'][i]['released'] else '0' for p in POLICIES)
            if len(set(bits)) < 2:
                continue
            item = dict(case=case, step=i+1, bits=bits)
            if bits not in choices or choices[bits]['step'] > i+1:
                choices[bits] = item
    return list(choices.values())


def synthesis(cases):
    """Nonadaptive optimum in the stated library; adaptive worst-case depth."""
    tests = probes(cases)
    columns = {}
    for i, name in enumerate(POLICIES):
        signature = ''.join(t['bits'][i] for t in tests)
        columns.setdefault(signature, []).append(name)
    groups = list(columns.values())
    signatures = list(columns)
    fixed = None
    for k in range(len(tests) + 1):
        for subset in combinations(range(len(tests)), k):
            distinct = {tuple(code[j] for j in subset) for code in signatures}
            if len(distinct) == len(signatures):
                fixed = list(subset)
                break
        if fixed is not None:
            break

    @lru_cache(None)
    def best(ids):
        if len(ids) == 1:
            return 0, dict(leaf=groups[ids[0]])
        optimum = None
        for j in range(len(tests)):
            no = tuple(i for i in ids if signatures[i][j] == '0')
            yes = tuple(i for i in ids if signatures[i][j] == '1')
            if not no or not yes:
                continue
            left, right = best(no), best(yes)
            height = 1 + max(left[0], right[0])
            if optimum is None or height < optimum[0]:
                optimum = height, dict(test=j, no=left[1], yes=right[1])
        require(optimum is not None, 'unseparated diagnostic groups')
        return optimum

    depth, tree = best(tuple(range(len(groups))))
    return dict(order=list(POLICIES), tests=tests, groups=groups, fixed=fixed, tree=tree,
                depth=depth, lower_bound=(len(groups)-1).bit_length())
