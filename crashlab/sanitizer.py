"""Write-ahead-logging protocol sanitizer.

Checks one recorded trace (no crash states needed) against the ordering rules
a physical redo log must obey.  A broken rule points at the faulty code path
directly, which complements crash exploration: exploration shows the
*consequence* of a defect, the sanitizer shows its *cause*.

  W1  a home block is written while no commit record is on disk
  W2  the commit record names a log slot that was not written in this
      transaction
  W3  a home block written under a commit record is not named by it, or
      differs from its logged copy
  W4  the commit record is erased before every named block was installed
  W5  a log slot is overwritten while a commit record is still on disk
  W6  a transaction ends with the commit record still on disk
  B1  (barrier traces) no FLUSH between log data and the commit record
  B2  (barrier traces) no FLUSH between the commit record and the first install
  B3  (barrier traces) no FLUSH between the last install and the erase
  B4  (barrier traces) no FLUSH between the erase and the next log write
"""
from .fsmodel import Layout

HINTS = {
    'W1': {'bitmap': 'balloc()/bfree() call bwrite() instead of log_write()',
           'inode': 'iupdate()/ialloc() call bwrite() instead of log_write(), or commit() installs before write_head()',
           'data': 'bzero()/writei() call bwrite() instead of log_write(), or commit() installs before write_head()'},
    'W2': 'commit() calls write_head() before write_log() finished',
    'W3': 'write_head() stores a wrong block count/list',
    'W4': 'commit() erases the header before install_trans()',
    'W5': 'commit() does not erase the header after install_trans()',
    'W6': 'commit() does not erase the header after install_trans()',
    'B1': 'missing flush after write_log()',
    'B2': 'missing flush after the committing write_head()',
    'B3': 'missing flush after install_trans()',
    'B4': 'missing flush after the erasing write_head()',
}


def sanitize(base, trace, expect_barriers=None):
    """Return a list of findings, one per (rule, block role), first occurrence."""
    layout = Layout(base)
    if expect_barriers is None:
        expect_barriers = any(e[0] == 'F' for e in trace.ev)
    head_n, head_blocks = layout.header(layout.get({}, layout.logstart))
    slots = {}            # log slot -> data written since the last erase
    installed = set()
    flushed = True        # a FLUSH has happened since the last write
    phase = 'idle'        # idle -> log -> committed -> installing -> idle
    findings, seen = [], set()

    def report(rule, index, block, note):
        role = layout.role(block)
        if (rule, role) in seen:
            return
        seen.add((rule, role))
        hint = HINTS[rule]
        findings.append(dict(rule=rule, event=index, block=block, role=role,
                             op=trace.op_of(index), txn=trace.txn_of(index), note=note,
                             hint=hint[role] if isinstance(hint, dict) else hint))

    boundaries = set(trace.quiet[1:])
    for index, event in enumerate(trace.ev, 1):
        if event[0] == 'F':
            flushed = True
        else:
            _, block, data = event
            role = layout.role(block)
            if role == 'log-header':
                n, blocks = layout.header(data)
                if n > 0:
                    for slot in range(len(blocks)):
                        if slot not in slots:
                            report('W2', index, block, f'slot {slot} not written before commit')
                    if expect_barriers and not flushed and phase == 'log':
                        report('B1', index, block, 'commit record may reach the disk before log data')
                    head_n, head_blocks, installed, phase = n, blocks, set(), 'committed'
                else:
                    if head_n > 0:
                        missing = [b for b in head_blocks if b not in installed]
                        if missing:
                            report('W4', index, block, f'blocks {missing[:4]} not installed yet')
                        elif expect_barriers and not flushed:
                            report('B3', index, block, 'erase may reach the disk before installs')
                    head_n, head_blocks, slots, phase = 0, [], {}, 'idle'
            elif role == 'log-data':
                if head_n > 0:
                    report('W5', index, block, 'log reused while a commit record is on disk')
                elif expect_barriers and not flushed and phase == 'idle':
                    report('B4', index, block, 'log reused before the erase is durable')
                slots[block - layout.logstart - 1] = data
                phase = 'log' if head_n == 0 else phase
            else:
                if head_n == 0:
                    report('W1', index, block, 'write is not protected by a commit record')
                else:
                    if block not in head_blocks or slots.get(head_blocks.index(block)) != data:
                        report('W3', index, block, 'not covered by the commit record')
                    elif expect_barriers and not flushed and phase == 'committed':
                        report('B2', index, block, 'install may reach the disk before the commit record')
                    installed.add(block)
                    phase = 'installing'
            flushed = False
        if index in boundaries and head_n > 0:
            report('W6', index, layout.logstart, 'transaction ended with a commit record on disk')
    return findings
