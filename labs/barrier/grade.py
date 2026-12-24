#!/usr/bin/env python3
"""给写屏障内核实验评分。需要 Linux 或 WSL、QEMU 7 以上和 RISC-V 工具链。

    python3 grade.py                评当前目录的 xv6/
    python3 grade.py 路径/xv6       评另一份提交，只取其中的 kernel/
"""
import argparse
import json
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from crashlab.kernlab import GuestError, grade, report  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tree', type=Path, nargs='?', default=HERE / 'xv6', help='xv6 目录，默认是本目录下的 xv6')
    ap.add_argument('--json', type=Path, help='另存完整结果')
    args = ap.parse_args()
    if not (args.tree / 'kernel').is_dir():
        ap.error(f'{args.tree} 里没有 kernel/')
    for tool in ('make', 'qemu-system-riscv64'):
        if not shutil.which(tool):
            ap.error(f'没有找到 {tool}，安装方法见 README.md')
    expected = json.loads((HERE / 'expected.json').read_text(encoding='utf-8'))
    try:
        result = grade(args.tree / 'kernel', HERE / 'xv6', expected)
    except GuestError as error:
        print(f'没有得分　{error}')
        return 1
    print(report(result))
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return 0 if result['score'] == 100 else 1


if __name__ == '__main__':
    raise SystemExit(main())
