"""Instrument a private copy of xv6: write tracing, markers, mutants, barriers.

The official tree under xv6/ is never modified.  Everything here is applied to
a throw-away copy, and every edit is anchored on an exact, unique source line
so that an upstream change fails loudly instead of patching the wrong place.
"""
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]

# Runtime-selectable planted defects (crashctl arm argument, low byte).
MUTANTS = {
    0: ('native', 'unmodified commit protocol'),
    1: ('early-clear', 'commit(): header erased before blocks are installed'),
    2: ('install-before-commit', 'commit(): home blocks written before the commit record'),
    3: ('short-header', 'commit(): commit record lists n-1 blocks'),
    4: ('unlogged-balloc', 'balloc(): bitmap update bypasses the log'),
    5: ('unlogged-iupdate', 'iupdate(): inode update bypasses the log'),
    6: ('head-before-log', 'commit(): commit record written before log data'),
    7: ('skip-clear', 'commit(): header never erased after install'),
    8: ('unlogged-bzero', 'bzero(): zeroing a fresh block bypasses the log'),
    9: ('unlogged-bfree', 'bfree(): bitmap update bypasses the log'),
}

VIRTIO_GLOBALS = r'''// ---- CrashLab probe (lab only; one CPU, serial workload) ----
int crashlab_armed, crashlab_bug;
#ifndef CL_BARRIER_DEFAULT
#define CL_BARRIER_DEFAULT 0
#endif
int crashlab_barrier = CL_BARRIER_DEFAULT;

uint64
sys_crashctl(void)
{
  int cmd, arg;
  argint(0, &cmd);
  argint(1, &arg);
  if(cmd == 0){
    crashlab_bug = arg & 0xff;
    crashlab_barrier = (arg >> 8) & 0xff;
    crashlab_armed = 1;
    printk("CL_ARM %d %d\n", crashlab_bug, crashlab_barrier);
  } else if(cmd == 1){
    printk("CL_OP %d\n", arg);
  } else if(cmd == 2){
    printk("CL_RET %d\n", arg);
  } else if(cmd == 3){
    printk("CL_DONE\n");
  } else
    return -1;
  return 0;
}

static void
cl_dump(struct buf *b)
{
#ifdef CL_QUIET
  return;
#endif
  static char hex[2 * BSIZE + 1];
  static const char digit[] = "0123456789abcdef";
  int n = BSIZE;
  while(n > 0 && b->data[n - 1] == 0)
    n--;
  for(int i = 0; i < n; i++){
    hex[2 * i] = digit[b->data[i] >> 4];
    hex[2 * i + 1] = digit[b->data[i] & 15];
  }
  hex[2 * n] = 0;
  printk("CL_W %d %s.\n", b->blockno, hex);
}

static void
cl_flushed(void)
{
#ifndef CL_QUIET
  printk("CL_F\n");
#endif
}

static struct disk {'''

VIRTIO_FLUSH = r'''
// Write barrier: ask the device to make every completed write durable.
#define VIRTIO_BLK_T_FLUSH 4
void
virtio_disk_flush(void)
{
  static struct buf fb;
  int idx[3];

  acquire(&disk.vdisk_lock);
  while (alloc3_desc(idx) != 0) {
    sleep_prepare(&disk.free[0]);
    release(&disk.vdisk_lock);
    sleep();
    acquire(&disk.vdisk_lock);
  }
  free_desc(idx[1]); // a flush has no data descriptor

  struct virtio_blk_req *buf0 = &disk.ops[idx[0]];
  buf0->type = VIRTIO_BLK_T_FLUSH;
  buf0->reserved = 0;
  buf0->sector = 0;
  disk.desc[idx[0]].addr = (uint64)buf0;
  disk.desc[idx[0]].len = sizeof(struct virtio_blk_req);
  disk.desc[idx[0]].flags = VRING_DESC_F_NEXT;
  disk.desc[idx[0]].next = idx[2];
  disk.info[idx[0]].status = 0xff;
  disk.desc[idx[2]].addr = (uint64)&disk.info[idx[0]].status;
  disk.desc[idx[2]].len = 1;
  disk.desc[idx[2]].flags = VRING_DESC_F_WRITE;
  disk.desc[idx[2]].next = 0;

  fb.disk = 1;
  disk.info[idx[0]].b = &fb;
  disk.avail->ring[disk.avail->idx % NUM] = idx[0];
  io_fence();
  disk.avail->idx += 1;
  io_fence();
  *R(VIRTIO_MMIO_QUEUE_NOTIFY) = 0;
  while (fb.disk == 1) {
    sleep_prepare(&fb);
    release(&disk.vdisk_lock);
    sleep();
    acquire(&disk.vdisk_lock);
  }
  disk.info[idx[0]].b = 0;
  free_chain(idx[0]);
  release(&disk.vdisk_lock);
}

void
virtio_disk_intr()'''

COMMIT = r'''extern int crashlab_armed, crashlab_bug, crashlab_barrier;
void virtio_disk_flush(void);
#define CL_FLUSH(level) do { if(crashlab_barrier >= (level)) virtio_disk_flush(); } while(0)

static void
commit()
{
  if (log.lh.n > 0) {
    int bug = crashlab_bug, n = log.lh.n;
    if(bug == 6) write_head();     // M6: commit record before log data
    write_log();                   // Write modified blocks from cache to log
    CL_FLUSH(1);                   // barrier: log data durable before commit
    if(bug == 2) install_trans(0); // M2: home blocks before commit record
    if(bug == 3) log.lh.n = n - 1; // M3: commit record misses a block
    if(bug != 6) write_head();     // Write header to disk -- the real commit
    log.lh.n = n;
    CL_FLUSH(1);                   // barrier: commit durable before install
    if(bug == 1){                  // M1: erase the record too early
      log.lh.n = 0;
      write_head();
      log.lh.n = n;
    }
    if(bug != 2) install_trans(0); // Now install writes to home locations
    CL_FLUSH(1);                   // barrier: install durable before erase
    log.lh.n = 0;
    if(bug != 7) write_head();     // Erase the transaction from the log
    CL_FLUSH(2);                   // barrier: erase durable before log reuse
  }
}'''


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise RuntimeError(f'patch anchor changed: {path}: {before!r}')
    path.write_text(text.replace(before, after))


def prepare(tree, barrier_default=0, quiet=False):
    """Create an instrumented source copy at *tree*."""
    shutil.copytree(ROOT / 'xv6', tree)
    subprocess.run(['make', 'clean'], cwd=tree, check=True, stdout=subprocess.DEVNULL)
    replace(tree / 'kernel/syscall.h', '#define SYS_sync   22',
            '#define SYS_sync   22\n#define SYS_crashctl 23')
    replace(tree / 'kernel/syscall.c', 'extern uint64 sys_sync(void);',
            'extern uint64 sys_sync(void);\nextern uint64 sys_crashctl(void);')
    replace(tree / 'kernel/syscall.c', '[SYS_sync]    = sys_sync,',
            '[SYS_sync]    = sys_sync,\n  [SYS_crashctl] = sys_crashctl,')
    with (tree / 'user/usys.pl').open('a') as f:
        f.write('\nentry("crashctl");\n')
    with (tree / 'user/user.h').open('a') as f:
        f.write('\nint crashctl(int, int);\n')
    replace(tree / 'Makefile', '\t$U/_sync\\', '\t$U/_clrun\\\n\t$U/_sync\\')
    replace(tree / 'Makefile', 'CFLAGS += -MD',
            f'CFLAGS += -MD\nCFLAGS += -DCL_BARRIER_DEFAULT={int(barrier_default)}'
            + ('\nCFLAGS += -DCL_QUIET' if quiet else ''))

    driver = tree / 'kernel/virtio_disk.c'
    replace(driver, 'static struct disk {', VIRTIO_GLOBALS)
    replace(driver, '  features &= ~(1 << VIRTIO_BLK_F_FLUSH);\n', '')
    replace(driver, '\nvoid\nvirtio_disk_intr()', VIRTIO_FLUSH)
    replace(driver, '    b->disk = 0; // disk is done with buf',
            '''    if(disk.ops[id].type == VIRTIO_BLK_T_OUT)
      cl_dump(b);
    else if(disk.ops[id].type == VIRTIO_BLK_T_FLUSH)
      cl_flushed();
    b->disk = 0; // disk is done with buf''')

    log = tree / 'kernel/log.c'
    replace(log, '''static void
commit()
{
  if (log.lh.n > 0) {
    write_log();      // Write modified blocks from cache to log
    write_head();     // Write header to disk -- the real commit
    install_trans(0); // Now install writes to home locations
    log.lh.n = 0;
    write_head(); // Erase the transaction from the log
  }
}''', COMMIT)
    replace(log, 'static void recover_from_log(void);',
            'static void recover_from_log(void);\nextern int crashlab_barrier;\nvoid virtio_disk_flush(void);')
    replace(log, '''  install_trans(1); // if committed, copy from log to disk
  log.lh.n = 0;
  write_head(); // clear the log''', '''  install_trans(1); // if committed, copy from log to disk
  if(crashlab_barrier >= 1) virtio_disk_flush();
  log.lh.n = 0;
  write_head(); // clear the log
  if(crashlab_barrier >= 2) virtio_disk_flush();''')
    replace(log, '    commit();\n    acquire(&log.lock);',
            '    commit();\n    { extern int crashlab_armed; if(crashlab_armed) printk("CL_TE\\n"); }\n    acquire(&log.lock);')

    fs = tree / 'kernel/fs.c'
    replace(fs, '#define min(a, b) ((a) < (b) ? (a) : (b))',
            '#define min(a, b) ((a) < (b) ? (a) : (b))\nextern int crashlab_bug;')
    replace(fs, '  memset(bp->data, 0, BSIZE);\n  log_write(bp);',
            '  memset(bp->data, 0, BSIZE);\n  if(crashlab_bug == 8) bwrite(bp); else\n  log_write(bp);')
    replace(fs, '        bp->data[bi / 8] |= m;           // Mark block in use.\n        log_write(bp);',
            '        bp->data[bi / 8] |= m;           // Mark block in use.\n        if(crashlab_bug == 4) bwrite(bp); else\n        log_write(bp);')
    replace(fs, '  bp->data[bi / 8] &= ~m;\n  log_write(bp);',
            '  bp->data[bi / 8] &= ~m;\n  if(crashlab_bug == 9) bwrite(bp); else\n  log_write(bp);')
    replace(fs, '  memmove(dip->addrs, ip->addrs, sizeof(ip->addrs));\n  log_write(bp);',
            '  memmove(dip->addrs, ip->addrs, sizeof(ip->addrs));\n  if(crashlab_bug == 5) bwrite(bp); else\n  log_write(bp);')
    (tree / 'user/clrun.c').write_text((ROOT / 'workloads/clrun.c').read_text())


def build(tree, log_path):
    with open(log_path, 'wb') as f:
        subprocess.run(['make', '-j4', 'kernel/kernel', 'fs.img'], cwd=tree,
                       stdout=f, stderr=subprocess.STDOUT, check=True)
    return tree / 'kernel/kernel', tree / 'fs.img'
