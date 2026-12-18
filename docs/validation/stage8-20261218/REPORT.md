# 第八阶段实测报告（2026-12-18）

由 `scripts/stage8.py render` 根据 `report.json` 生成，数字均为本次实测。状态：**PASS**。

- 上游提交：`fa2ddcb7ca87a77af579380a6eafd5aff163b44f`
- 工具：QEMU emulator version 8.2.2 (Debian 1:8.2.2+ds-0ubuntu1.20)；riscv64-linux-gnu-gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0
- 探针内核 SHA-256：`1e6668bcfac2d17507b8eb5d42726dca92c83a19654fa68b0b752da63173f538`
- 基准镜像 SHA-256：`0de734805c80c623fc9fda7a5b4fa7f4a2ca9dcc11c1d32dfaaba2236fefaaf4`

## 1. 原生 xv6：三种崩溃模型

负载 3112 个（seeds 13、exhaustive-1 3、exhaustive-2 23、exhaustive-3 224、exhaustive-4 2631、random 300，去重后计数），共 170676 次块写、17240 个事务。

| 模型 | 崩溃状态数 | 通过 | 结构损坏 | 原子性 | 持久性 | 恢复故障 | 仅字节差异 | 失败负载数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| prefix | 173788 | 173788 | 0 | 0 | 0 | 0 | 0 | 0 |
| torn | 123864 | 123864 | 0 | 0 | 0 | 0 | 0 | 0 |
| vcache1 | 4358956 | 1619397 | 1799083 | 900428 | 2 | 0 | 40046 | 3112 |

易失缓存模型下最小失败现场：负载 `c:a`，第 4 次写之后崩溃，丢失写 无，恢复期丢失安装块 [34]，判定 structural：directory 1: dangling entry。

## 2. 写屏障加固

| 屏障级别 | 模型 | 崩溃状态数 | 通过 | 结构损坏 | 原子性 | 持久性 | 恢复故障 | 仅字节差异 | 失败负载数 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | prefix | 17241 | 17241 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1 | torn | 11786 | 11786 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1 | vcache2 | 98339 | 79900 | 15502 | 2937 | 0 | 0 | 0 | 356 |
| 1 | 协议检查器 | 规则：B4 | | | | | | | |
| 2 | prefix | 17241 | 17241 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 | torn | 11786 | 11786 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 | vcache2 | 78284 | 78284 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 | 协议检查器 | 规则：无 | | | | | | | |

级别 1 的最小失败现场：负载 `c:a,a:a:600:2`，第 12 个事件后崩溃，丢失写 [11]，判定 structural：inode 16: invalid type。

## 3. 变异分析（植入缺陷）

变异得分：8/9 被杀死，1 个判定为等价变异体。模型：有序前缀 + 撕裂写。

| 编号 | 缺陷 | 结论 | 检出负载/总负载 | 仅字节差异负载 | 协议检查器首要规则 | 最小化后的复现负载 |
| ---: | --- | --- | ---: | ---: | --- | --- |
| 1 | early-clear：commit(): header erased before blocks are installed | killed | 259/259 | 0 | W4×259 | `m:d` |
| 2 | install-before-commit：commit(): home blocks written before the commit record | killed | 259/259 | 0 | W1×259 | `m:d` |
| 3 | short-header：commit(): commit record lists n-1 blocks | killed | 253/259 | 0 | W3×259 | `m:d` |
| 4 | unlogged-balloc：balloc(): bitmap update bypasses the log | killed | 239/259 | 0 | W1×239 | `m:d` |
| 5 | unlogged-iupdate：iupdate(): inode update bypasses the log | killed | 259/259 | 0 | W1×259 | `m:d` |
| 6 | head-before-log：commit(): commit record written before log data | killed | 259/259 | 0 | W2×259 | `m:d` |
| 7 | skip-clear：commit(): header never erased after install | killed | 256/259 | 0 | W6×259 | `m:d,c:d/a` |
| 8 | unlogged-bzero：bzero(): zeroing a fresh block bypasses the log | equivalent | 0/259 | 3 | W1×239 | — |
| 9 | unlogged-bfree：bfree(): bitmap update bypasses the log | killed | 35/259 | 0 | W1×35 | `m:d,m:d/e,u:d/e` |

## 4. 模型保真度（与真实内核差分）

13 个种子负载的全部 603 个有序前缀崩溃镜像交给真实 xv6 内核启动恢复：恢复写序列与恢复后磁盘逐字节一致 603 个，不一致 0 个。

## 5. 性能

- 原生内核阶段共判定 4656608 个崩溃状态，离线探索 CPU 时间 791.14 秒，录制 CPU 时间 1874.71 秒。
- 离线模型每状态 170 微秒；真实内核启动恢复每状态 0.2968 秒；比值约 1746.9 倍。
- 全流程墙钟时间 1237.3 秒，4 个并行进程。

## 6. 加固内核回归

| 屏障级别（编译期默认） | usertests | 用时（秒） |
| ---: | --- | ---: |
| 0 | ALL TESTS PASSED | 165.1 |
| 2 | ALL TESTS PASSED | 173.7 |

基础设施错误：0 条。
