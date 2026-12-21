"""Export a single readable counterexample and a small independent checker."""
from shutil import copyfile

from .checks import ROOT, SEED_DIR, digest, json_text, require, write
from .gate import raw_serial
from .powercut import POWERCUT
from .serial import CAPTURE, unbase64


def export_witness(e, clear, path):
    selected = [n for n in e.lineage if e.model.legacy['trials'][n]['clear'] == clear]
    require(len(selected) == 1, '请选择有三份读取记录的唯一清头位置')
    trial = selected[0]
    source = e.model.legacy['trials'][trial]['source']
    data = e.records[CAPTURE]
    path.mkdir(parents=True, exist_ok=False)
    copyfile(ROOT / 'labs/stage10/verify_witness.py', path / 'verify_witness.py')
    copyfile(ROOT / 'LICENSE', path / 'LICENSE')
    copyfile(ROOT / 'xv6/LICENSE', path / 'LICENSE-xv6')
    copyfile(SEED_DIR / 'traces' / source, path / 'trace.json.gz')
    copyfile(SEED_DIR / 'traces/base.img.gz', path / 'base.img.gz')
    info = dict(format='crashlab.witness.v1', clear=clear, source=source,
                powercut_sha256=e.hashes[POWERCUT],
                base=digest(e.model.layout.base), capture_sha256=e.hashes[CAPTURE], records={})
    for read, blob in zip(data['reads'], e.files, strict=True):
        if read['trial'] != trial:
            continue
        key = read['path']
        recovery = next(r for r in data['recovery'] if r['trial'] == trial and r['path'] == key)
        info['records'][key] = dict(input=read['input_sha256'], after=recovery['actual_sha256'])
        pair = next(r for r in e.records[POWERCUT]['runs']
                    if r['trial'] == trial and r['path'] == key)
        (path / (key+'.cut.log')).write_bytes(raw_serial(pair['cut_serial'], key))
        (path / (key+'.stock.log')).write_bytes(unbase64(pair['restart_serial'], key))
        (path / (key+'.recovery.log')).write_bytes(unbase64(recovery['serial'], key))
        (path / (key+'.read.log')).write_bytes(unbase64(read['serial'], key))
        (path / (key+'.bin')).write_bytes(blob)
    write(path / 'case.json', json_text(info, pretty=True))
    write(path / 'README.md', f"""# 单案复核　W{clear} / W{clear+1}

用 Python 3.10 以上运行 `python3 -I -B verify_witness.py`。脚本只使用本目录和标准库。
三份 `.bin` 是 xv6 的完整读取。每份 `.read.log` 与 `.recovery.log` 来自不同启动，
均含原始串口字节，请勿用文本编辑器保存。`normal` 正常，`held` 暂停，`early` 提前复用。

输入来自 CrashLab 的 {source}、基础镜像、capture-v1.json 和 powercut-v1.json。
另有三对同盘重启证据。每组 `.cut.log` 来自装有单块易失缓存的临时内核，
`.stock.log` 来自用同一盘启动的上游内核。仍须将两种内核的职责分开。
脚本独立重放写入、解析日志头、比较恢复写、沿直接块读取 d/a 并与真实 cat 字节对照。
它还从第一台虚拟机的实际写入重建中断盘，比较第二次启动的目标块和 cat 字节。
它只支持本案例的小文件，不能替代全工程的结构检查、事务判据或来源审查。
`case.json` 记录原采集摘要，独立目录自身没有外部签名。请保留两份许可。
本工具由 OpenAI Codex（GPT-6）辅助生成。
""")
