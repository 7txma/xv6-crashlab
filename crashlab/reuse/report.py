"""A human-readable report and the JSON payload for the offline teaching page."""
from .archive import PIN
from .checks import ROOT, json_text, require, write
from .continuations import tables
from .gate import GATE, raw_serial
from .powercut import POWERCUT
from .records import reference
from .serial import CAPTURE, encode, unbase64

DEMO = ROOT / 'labs/stage10/demo.html'
RULES = {'slot': '只看槽位', 'generation': '核对代次', 'request': '核对编号',
         'both': '代次和编号', 'guard': '按二元组隔离', 'coarse': '按编号隔离', 'reject': '全部拒绝'}
ROUTES = {'normal': '正常复用', 'held': '暂停复用', 'early': '提前复用', 'durable_stop': '清头已持久但未放行'}


def same_disk(evidence):
    """Compact observed console excerpts, retaining case and comparison ids."""
    comparisons = {row['cut']: row for row in evidence.powercut['controls']}
    readings = {(r['input_sha256'], r['path']): r for r in evidence.powercut['reads']}
    pairs = {}
    for row in evidence.records[POWERCUT]['runs']:
        first = raw_serial(row['cut_serial'], POWERCUT)
        second = unbase64(row['restart_serial'], POWERCUT)
        tail = first[first.index(b'CL_BUF '):]
        start = [line.decode('ascii') for line in tail.splitlines()
                 if line.startswith((b'CL_BUF ', b'CL_GATE_', b'CL_STEP ', b'CL_W ', b'CL_F'))]
        start = [line[:24] + '…' if line.startswith(('CL_BUF ', 'CL_W ')) else line for line in start]
        finish = [line.decode('ascii') for line in second.partition(b'$ ')[0].splitlines()
                  if line.startswith((b'recovering tail ', b'panic:', b'init: '))]
        pairs[row['trial'], row['path']] = dict(
            id=row['id'], rule=row['rule'], stimulus=row['scenario'], first=start, stock=finish,
            read=readings.get((row['interrupted_sha256'], row['path'])),
            control=comparisons.get(row['id']), interrupted=row['interrupted_sha256'],
            after=row['recovered_sha256'], outcome=row['outcome'])
    return pairs


def boundaries(evidence):
    model = evidence.model
    boot = evidence.records[CAPTURE]['boot']
    pairs = same_disk(evidence)
    trials = []
    for i, row in enumerate(model.legacy['trials']):
        trials.append(dict(source=row['source'], clear=row['clear'], reuse=row['reuse'],
                           workload=row['workload'], detail=model.explanations[i],
                           relaxed=row['relaxed'], paths={}))
    for disk, observed in zip(model.disks + model.stopped, boot):
        reason = ''
        if observed['outcome'] == 'panic':
            raw = unbase64(observed['serial'], 'panic')
            reason = raw.rsplit(b'panic: ', 1)[1].strip().decode('ascii')
        trials[disk.trial]['paths'][disk.path] = dict(
            kind=disk.kind, input=disk.input_sha256, recovered=disk.expected_sha256,
            blocks=[b for b, _ in disk.writes], fsck=disk.fsck_result,
            boot=observed['outcome'], panic=reason, pair=pairs[disk.trial, disk.path])
    return trials


def witnesses(evidence):
    model = evidence.model
    examples = {}
    for disk, raw in zip(model.read_cases, evidence.files):
        row = model.legacy['trials'][disk.trial]
        case = examples.setdefault(disk.trial, dict(
            trial=disk.trial, clear=disk.clear, source=disk.source,
            lineage=evidence.lineage[disk.trial], reference=encode(reference(row['workload'])),
            files={}))
        case['files'][disk.path] = encode(raw)
    return list(examples.values())


def excerpts(evidence):
    """Display observed states; elide just the long CL_W payload on screen."""
    data = []
    for row in evidence.records[GATE]['runs']:
        raw = raw_serial(row['zlib_serial'], GATE)
        tail = raw[raw.index(b'CL_GATE_BEGIN '):]
        lines = [l.decode('ascii') for l in tail.splitlines()
                 if l.startswith((b'CL_GATE_', b'CL_STEP ', b'CL_W ', b'CL_F'))]
        lines = [l[:24] + '…' if l.startswith('CL_W ') else l for l in lines]
        data.append(dict(id=row['id'], trial=row['trial'], tags=row['tags'], rule=row['rule'],
                         scenario=row['scenario'], path=row['path'], lines=lines))
    return data


def payload(evidence):
    old = evidence.model.legacy
    return dict(format='crashlab.report.v1', manifest_sha256=PIN, files=evidence.hashes,
                baseline=old['baseline'], history=evidence.history, serial=evidence.serial,
                gate=evidence.gate, gates=excerpts(evidence), powercut=evidence.powercut,
                formal=evidence.formal, protocol=evidence.protocol,
                continuations=tables(evidence.protocol),
                legacy={k: v for k, v in old.items() if k != 'trials'},
                trials=boundaries(evidence), examples=witnesses(evidence),
                images=len({d.input_sha256 for d in evidence.model.disks + evidence.model.stopped}),
                rules=RULES, routes=ROUTES)


def summary(e):
    old, obs = e.model.legacy, e.history
    a, b, s, g = old['ablation'], obs['early_boot'], e.serial, e.gate
    cut = e.powercut
    graph = [row for v in e.protocol['variants'] for row in v['graph']]
    guarded = [r for r in graph if r['rule'] == 'guard']
    certified = e.formal['graphs']
    return [
        f"原实验　{old['seeds']} 条种子，{old['transactions']} 个事务，{old['boundaries']} 个复用边界，"
        f"每个观察点 {obs['observations']} 组，{obs['distinct_images']} 份不同镜像",
        f"旧调度　{a['cases']} 组，{a['notifications']} 条迟到通知，四种规则误收 "
        + ' / '.join(map(str, a['matches'].values())),
        f"提前复用　{b['panic']} 次 panic，{b['structural']} 次能启动但结构有误，"
        f"{b['atomicity']} 次结构通过但内容有误",
        f"新版 QEMU 归档　{s['counts']['recovery']['recovered']} 次恢复，"
        f"{s['counts']['boot']['shell']} 次进 shell，{s['counts']['boot']['panic']} 次 panic，"
        f"{len(e.files)} 次读取共 {s['guest_bytes']} 字节",
        f"内核对照　{g['observations']} 次，{g['steps']} 步，"
        f"其中 {sum(g['broken_contract'].values())} 次故意违反排空契约",
        f"同盘重启　{cut['pairs']} 对，{cut['unique_inputs']} 份不同中断盘，"
        f"{cut['restart']['shell']} 次进 shell，{cut['restart']['panic']} 次 panic，"
        f"{len(cut['reads'])} 次读取共 {cut['guest_bytes']} 字节",
        f"有限状态　{len(graph)} 张图，共 {sum(r['states'] for r in graph)} 个状态，"
        f"{sum(r['edges'] for r in graph)} 条边。二元组隔离在契约内有 "
        f"{sum(r['bad_edges'] for r in guarded)} 条误收边，"
        f"{sum(r['failed_service'] for r in guarded)} 个有条件进度失败状态",
        f"SPIN 对照　隔离策略 {sum(r['states'] for r in certified)} 个状态，"
        f"{sum(r['edges'] for r in certified)} 条转移逐条一致，"
        f"{sum(r['obligations'] for r in certified)} 个待办状态通过进度检查",
        f"协议变异　{sum(bool(f['result']['shortest'] or f['result']['service_witness']) for f in e.protocol['mutants'])}"
        f" / {len(e.protocol['mutants'])} 种错误改法找到反例",
    ] + [f"W{r['clear']}　{r['size']} 字节，首次差异 {r['first_offset']}，"
         f"不同字节 {r['differing_bytes']}" for r in obs['reads'] if r['differing_bytes']]


def markdown(e, continuations=None):
    graphs = tables(e.protocol) if continuations is None else continuations
    lines = ['# CrashLab　I/O 完成了，数据就安全吗？', '',
             '本报告在宿主机只读回放。QEMU 字样表示已核对的采集记录。', '']
    lines.extend('- ' + s for s in summary(e))
    lines.extend(['', '## 字节从何处来', ''])
    for trial, story in e.lineage.items():
        w = e.model.legacy['trials'][trial]['clear']
        src, dst = story['intended'], story['victim']
        lines.append(f"- W{w+1} 写入日志槽 {story['slot']}。无崩溃续跑的 W{story['future_commit']} "
                     f"指向块 {story['next_home']}（{src['name']} + {src['offset']}）。"
                     f"若丢失 W{w}，W{story['old_commit']} 的旧头会指向块 {story['old_home']}，"
                     f"污染 {dst['name']} + {dst['offset']}。块内仍相同的字节数为 "
                     f"{len(story['unchanged_offsets'])}。")
    lines.extend(['', '## 四种切面', '', '每个切面遍历同一批事务边界。'])
    for name, counts in e.protocol['storage'].items():
        lines.append(f"- {ROUTES[name]}　{counts}")
    lines.extend(['', '## 同一虚拟盘的两次启动', '',
                  '第一轮由实验驱动将清头暂存一块，第二轮用上游内核重启原盘。两轮之间主机只读盘。'
                  '下表是第二轮的全部文件读回。序号为清头的写序号。首处从零算起。', '',
                  '|清头|条件|长度|首处不同|不同字节数|文件 SHA-256|', '|---:|---|---:|---:|---:|---|'])
    for r in e.powercut['reads']:
        first = r['first_offset'] if r['first_offset'] is not None else '无'
        lines.append(f"|W{r['clear']}|{ROUTES[r['path']]}|{r['size']}|{first}|"
                     f"{r['differing_bytes']}|`{r['file_sha256']}`|")
    paired = e.powercut['controls']
    lines.extend(['', f"两个样本中，有 {len(paired)} 对与直接同步盘使用同样的输入，"
                  f"内核逐步决策相同。其中 {sum(c['disk_changed'] for c in paired)} 对中断盘不同。"
                  "仅误收且清头没有写回时，旧头才会把新槽送往旧地址。"])
    for v in e.protocol['variants']:
        tests, cost = v['diagnostic'], v['cost']
        lines.extend(['', f"## 每代 {v['tags']} 个编号", '',
                      '前四个计数列的分母是每种策略的目标请求数。状态图独立枚举，旧消息误收后停止展开。', '',
                      '|规则|目标请求|误收|合法完成|未放行|等待过排空|超时过|图状态|误收边 / 总边|'
                      '进度失败 / 待办状态|最短误收时序|',
                      '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|'])
        for g in v['graph']:
            p = g['rule']
            item = v['totals'][p]
            counterexample = ' → '.join(g['shortest'] or ['无'])
            lines.append(f"|{RULES[p]}|{item['marked']}|{item['stale_accepted']}|{item['valid_completed']}|"
                         f"{item['stalled']}|{item['waited']}|{item['timed_out']}|{g['states']}|"
                         f"{g['bad_edges']} / {g['edges']}|{g['failed_service']} / {g['service_states']}|"
                         f"{counterexample}|")
        lines.extend(['', f"在当前探针库内有 {len(tests['groups'])} 个可分辨的类别。"
                      f"固定测试最少 {len(tests['fixed'])} 项，自适应测试最坏 {tests['depth']} 问。",
                      '', f"连续 {cost['calls']} 次合法调用，遍历 {cost['words']} 条重建序列。"
                      f"按二元组隔离与按编号隔离分别发出 {cost['paired_total']} 和 "
                      f"{cost['coarse_total']} 次排空请求。这里只数操作次数。"])
    lines.extend(['', '## 任意前缀之后，还能误收吗？', '',
                  '对每个安全前缀的终点逆向求最短距离。下表只选同时比较代次与编号的策略。'
                  '两种搜索都允许重复的成功通知。后者禁用未来的取消和重建。', '',
                  '|每代编号|状态数|从空队列出发|不再取消或重建|两种距离有别的状态数|',
                  '|---:|---:|---:|---:|---:|'])
    for n, group in graphs.items():
        g = group['both']
        a, b = g['unrestricted'], g['steady']
        changed = sum(x != y for x, y in zip(a, b, strict=True))
        lines.append(f'|{n}|{len(g["nodes"])}|{a[0]} 步|{b[0]} 步|{changed}|')
    checked = sum(len(g['both']['nodes']) for g in graphs.values())
    lines.extend(['', f'另用轮转游标和可能重复的同代编号直接计算。该公式与逆向搜索在 {checked} 个状态上逐一相符。'
                  '从空队列出发，不再取消和重建时，需先完成 N 次，再提交和误收，共 2N+2 步。',
                  '', '用 `python3 scripts/stage10.py plan --steady submit good` 指定前缀。'
                  '`shortest_suffix` 为 null 表示契约内没有误收路径，空列表表示已经误收。'
                  '`service` 检查提供合法成功时的行为。全部拒绝也能避免误收，却不能通过正对照。',
                  '', '## SPIN 与 Python 对照', '',
                  '从归档中逐条核对事件转移。进度另外使用带标记请求的时序逻辑检查。'
                  '仅在不再取消或重建、两个服务进程弱公平的条件下要求最终完成。', '',
                  '|每代编号|协议状态|转移|待办状态|时序逻辑乘积状态|',
                  '|---:|---:|---:|---:|---:|'])
    for g, fair in zip(e.formal['graphs'], e.formal['fair'], strict=True):
        lines.append(f"|{g['tags']}|{g['states']}|{g['edges']}|{g['obligations']}|"
                     f"{fair['product_states']}|")
    lines.extend(['', '撤掉公平性、排空确认永远丢失、全部拒绝时都找到了无限等待循环。'
                  '去掉分配隔离则触发误收。数值来自不同模型，不与上面的跨策略统计相加。',
                  '', '## 协议变异', ''])
    for item in e.protocol['mutants']:
        graph = item['result']
        witness = graph['shortest'] or graph['service_witness']
        outcome = '误收' if graph['shortest'] else '进度失败' if witness else '未检出'
        lines.append(f"- {item['label']}（{outcome}）　{' → '.join(witness or [])}")
    lines.extend(['', '## 共享复位域迁移', '',
                  '假设同一排空期间成员冻结，回执位只确认所覆盖的成员，所有成员一起恢复。', '',
                  '|成员数|两张回执的有序组合|任一确认即恢复的误收|要求单张覆盖造成的停滞|'
                  '按并集覆盖完成 / 等待|', '|---:|---:|---:|---:|---:|'])
    for group in e.protocol['coverage']['domains']:
        counts = group['totals']
        lines.append(f"|{group['size']}|{group['trials']}|{counts['any'].get('unsafe', 0)}|"
                     f"{counts['single'].get('stalled', 0)}|{counts['union']['complete']} / "
                     f"{counts['union']['wait']}|")
    lines.extend(['', '本题使用合成的队列与排空回执。不能从健康码推断排空完成。', '',
                  '## 证据边界', '',
                  '两代、单槽、可重复迟到的离散模型。确认不得重放，并覆盖两代的全部已退役请求。'
                  '进度要求停止取消和重建，排空确认及当前成功通知最终到达。'
                  '假设失效的时序单列，不计入安全结果。',
                  '', '宿主机合成丢写。C 探针在临时内核控制实际的 FLUSH 和下一次写入，'
                  '通知来自脚本。直接同步实验保留清头，同盘重启实验另设一块易失缓存。'
                  '没有物理设备故障或吞吐量结论。', '',
                  f'本版清单 SHA-256　`{PIN}`'])
    return '\n'.join(lines) + '\n'


def html(data, template=DEMO):
    text = template.read_text(encoding='utf-8')
    marker = '<script type="application/json" id="snapshot">'
    require(text.count(marker) == 1, 'teaching page has no unique data block')
    prefix, _, rest = text.partition(marker)
    _, end, suffix = rest.partition('</script>')
    require(end, 'teaching page has an unclosed data block')
    encoded = json_text(data).replace('<', r'\u003c').replace('>', r'\u003e').replace('&', r'\u0026')
    return prefix + marker + '\n' + encoded + end + suffix


def render(evidence, directory):
    data = payload(evidence)
    web = html(data)
    directory.mkdir(parents=True, exist_ok=False)
    write(directory / 'report.json', json_text(data, pretty=True))
    write(directory / 'report.md', markdown(evidence, data['continuations']))
    write(directory / 'report.html', web)
