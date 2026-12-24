# CrashLab · I/O 完成了，数据就安全吗？

**基于 xv6 的日志恢复与资源复用实验**　｜　操作系统原理 · 文件系统与并发控制

三个文件都能打开，都是 8,072 字节，文件系统结构检查也都通过。它们的内容一定相同吗？从一次 `cat d/a` 开始，追到日志槽里被放错位置的数据，再决定一条完成通知有没有权力放行下一笔写。

**第一次使用**　下载并解压工程，直接用浏览器打开 [离线实验页](labs/stage10/demo.html)。仓库网页只显示源码时，请打开本地文件。用左右方向键翻页，右下角可打开目录。先做样本 A 的预测，再看字节。全部内容已嵌入，不用联网、安装软件或接入设备。

**先修与目标**　建议学过 inode、块 I/O、日志和同步，能阅读 Python。完成后应能用磁盘上的具体字节反驳一次错误判断，写出两条区分通知策略的测试，并说明有限编号何时既能安全复用，又能让任务继续。

**选题与参照**　2026 华东区域赛操作系统原理赛道，方向（2）：在已有实验模块上做拓展和优化。参照的是 MIT xv6-riscv（`xv6/` 目录，版本见 [UPSTREAM_COMMIT](UPSTREAM_COMMIT)）及其文件系统实验。增量有三部分：让学生修改内核的[写屏障实验](labs/barrier/README.md)，两个只用 Python 的课堂实验（[第十阶段](labs/stage10/handout/README.md)、[第九阶段](labs/stage9/README.md)），以及支撑它们的崩溃状态录制、穷举和证据复核工具。AI 工具的使用情况见 [AI 使用说明](docs/ai.md)。逐项对照比赛要求的清单见[提交内容对照](docs/submission.md)。

**演示视频（三分半）**　[docs/video/crashlab-demo.mp4](docs/video/crashlab-demo.mp4)，分镜和旁白稿见[说明](docs/video/README.md)。内核实验另有一张可离线打开的[展示页](labs/barrier/overview.html)。

## 内核实验　写屏障：打开磁盘写缓存以后

上游 xv6 拒绝了 virtio 的 FLUSH 特性，QEMU 因此每写一块就刷一次盘。这个实验要学生在 `virtio_disk.c` 里实现刷盘请求，再到 `log.c` 的提交和恢复路径上找出必须刷盘的位置，做到任何时刻断电都能恢复，同时每个事务只刷 4 次。

```bash
python3 scripts/barrier_lab.py replay docs/validation/kernel-barrier
python3 scripts/barrier_lab.py export results/barrier-lab --check
```

第一条不需要 QEMU，由归档的磁盘轨迹重算十一个内核的得分。第二条需要 Linux 或 WSL、QEMU 和 RISC-V 工具链，导出 `student/` 与 `answer/` 两个工程并各评一次分，起始代码应得 0 分，参考答案 100 分，全程约半分钟。

评分器不改被测内核。QEMU 的 `blklogwrites` 在设备一侧记下磁盘收到的每次写和刷盘，包括三个处理器并发的负载；断电状态在宿主机上穷举，失败时打印最早的反例。

| 内核 | 八组负载的写 / 刷盘 | 得分 |
| --- | --- | --- |
| 上游 xv6 | 290 / 290 | 0，每写必刷 |
| 参考答案 | 286 / 112 | 100 |
| 去掉提交路径四处刷盘中的任意一处 | 290 至 306 / 84 至 90 | 40，附反例 |
| 去掉恢复路径两处刷盘中的任意一处 | 286 至 300 / 112 至 116 | 80，附反例 |
| 打开缓存但不刷盘 | 300 / 0 | 0，附反例 |

参考答案通过 xv6 的全部 usertests。[展示页](labs/barrier/overview.html) · [学生指导书](labs/barrier/README.md) · [教师说明与答案](labs/barrier/TEACHER.md) · [归档轨迹与评分记录](docs/validation/kernel-barrier/report.json)

## 第十阶段　从一条旧回复到一个错误字节

在项目根目录执行。需要 Python 3.10 以上和标准库，Windows 可用 `python`。两个输出目录应事先不存在。

```bash
python3 scripts/stage10.py replay docs/validation/stage10-reuse
python3 scripts/stage10.py run --out results/stage10
python3 scripts/stage10_lab.py results/stage10-lab --check
```

打开 `results/stage10/report.html`。无浏览器时读 `report.md`，程序可读 `report.json`。只给学生发放 `student/`。初始六个指定断言失败是练习起点，答案工程 15 项测试应全部通过。

| 三分钟走一遍 | 当场操作 | 需要解释的现象 |
| --- | --- | --- |
| 0–45 秒 | 字节取证选 A，提交预测，跳到首处差异 | 结构检查为什么漏过了一个文件块 |
| 45–105 秒 | 通知回放选同代绕回，保留两个编号，停在旧通知。切换到二元组隔离 | 相同的回复字段为什么有时要暂停发行 |
| 105–145 秒 | 走到末步，翻到下一页，点“核对这个磁盘切面”，改成清头丢失，比较两次启动 | 排空、FLUSH、下一次日志写分别在什么时候发生 |
| 145–180 秒 | 用黑盒诊断辨认未知策略，回到迁移题 B | 哪些错误只能通过内容和进度检出来 |

**自己出一道题**　在网页“自拟时序”里依次点提交、合法回复、提交。禁止后续取消和重建，猜猜还差几步可能误收。程序从当前状态给出最短反例，也可以让同一个请求正常完成。改用按二元组隔离，重放相同输入。命令行可用 `python3 scripts/stage10.py plan --rule both --tags 2 --steady submit good submit`。见[推导与逐状态检验](docs/stage10.md#换一个起点还差几步会误收)。

### 三种用法

- **学生**　参阅[实验指导书](labs/stage10/handout/README.md)，选用[双面实验单](labs/stage10/handout/sheet.html)或[纯文本版](labs/stage10/handout/WORKSHEET.md)。从编写覆盖层到实现协议，再在未知输入上验证。
- **教师**　参阅[评分与参考答案](labs/stage10/TEACHER.md)和[试课记录模板](labs/stage10/PILOT.md)（尚无课堂数据）。完成网页预测后，在“错块从哪里来”一页或目录里打开“课堂展板”，可按所选案例投影或打印 A3 横版。用 `python3 scripts/stage10.py faults --show reuse_timeout` 观察把超时当作排空的后果。
- **复核与答辩**　参阅[设计、实测与局限](docs/stage10.md)、[证据索引](docs/stage10-evidence.md)、[演示与课程对照](docs/stage10-defense.md)和[AI 辅助记录](docs/stage10-ai.md)。三组 RISC-V 客户机复验均需显式启动，默认命令不会启动 QEMU。

只想查证一个错误块时，可以取出案例 B。第二条命令只用导出目录和 Python 标准库，独立解析 xv6 日志头、目录与 inode，核对三份完整读回。

```bash
python3 scripts/stage10.py witness --clear 76 --out results/w76
python3 -I -B results/w76/verify_witness.py
```

**如何排除镜像合成器的干扰**　同一组断电条件还用另一条路径复验。临时 xv6 驱动把指定的清头写留在内存里，C 控制器决定是否执行 FLUSH 及下一次槽写。结束虚拟机，未插桩的上游内核从原盘启动。两次启动之间宿主机没有改盘。184 组实测与独立合成的镜像逐字节相符。详情见[同盘重启](docs/stage10.md#同盘重启)。

**实验边界**　负载和用户读回来自 QEMU 上的 xv6。队列、排空契约和单块易失缓存是实验设定。加速器重插用于讲请求归属，昇腾资料用于复位域迁移。没有实卡故障或原生 xv6 新缺陷的结论。

**协议会不会永远等下去**　[独立的 SPIN 模型](docs/stage10-formal.md)对照了二元组隔离的 3,240 条状态转移，并搜索无限等待路径。可在网页“证据复核”切换服务条件。离线复核读取已保存的 SPIN 记录，重新运行模型检查器需另装 SPIN 与 GCC。

**项目导航**　[写屏障内核实验](labs/barrier/README.md) · [第十阶段](docs/stage10.md) · [第九阶段](docs/stage9.md) · [屏障研究](docs/barriers.md) · [第八阶段](docs/stage8.md) · [第七阶段](docs/stage7.md) · [原始证据](docs/validation) · [环境](docs/setup.md)

## 第九阶段　从日志槽到设备槽位

操作系统何时可以复用一个 I/O 资源？[课堂实验](labs/stage9/README.md)先用 xv6 的日志轨迹验证持久化边界，再用虚拟加速卡验证设备重插和请求重试后的完成通知。提供题目、参考答案和离线交互演示。[实验设计与结果](docs/stage9.md)分别说明 Linux/QEMU 虚拟显示设备实测、GPU 掉卡模拟和昇腾 NPU 合成事件的适用范围。[AI 辅助记录](docs/stage9-ai.md)

```bash
python3 scripts/stage9_lab.py results/io-lab
python3 scripts/stage9.py run --out results/stage9-demo
python3 scripts/stage9.py replay docs/validation/stage9-hotplug
```

使用 Python 3.10 以上版本和标准库。打开 `results/stage9-demo/report.html`，在场景 01 的第 8 个事件比较只检查槽位与同时检查设备代次、请求轮次的结果。蓝色数字是控制器此刻持有的，红色数字是通知带来的，叠不齐就不能接收。

## 第八阶段：一次录制、离线穷举

每个负载只在 QEMU 里运行一次并录下全部块写，崩溃镜像、日志恢复和一致性判定都在宿主机离线完成。设计见 [docs/stage8.md](docs/stage8.md)，2026-12-18 实测见 [REPORT.md](docs/validation/stage8-20261218/REPORT.md)。

- **三种崩溃模型**：有序前缀、扇区撕裂写、易失写缓存（含恢复期二次崩溃）。
- **自动判据**：由无崩溃运行的事务边界状态推导原子性与持久性，不再为每个用例手写期望。
- **规模**：3112 个负载（种子 + 长度 1–4 有界穷举 + 300 个随机），原生内核共判定 4656608 个崩溃状态；离线模型每状态约 170 微秒，是逐状态启动真实内核（0.297 秒）的约 1747 倍。
- **原生 xv6**：有序前缀 173788 个状态、撕裂写 123864 个状态全部通过。易失缓存模型下 3112 个负载全部出现违例，原因是 xv6 关闭了 FLUSH 特性、日志层不设写屏障。这是假设边界，不是新缺陷。
- **写屏障加固**：在探针内核实现 virtio FLUSH 与四处屏障。只加前三处时工具仍在 356 个负载上找到违例（擦除未持久就复用日志）；四处齐全后 78284 个易失缓存状态全部通过，完整 usertests 通过。
- **变异分析**：9 个植入缺陷，8 个被检出，1 个（未记日志的 bzero）判定为等价变异体；协议检查器对 9 个全部给出违反的写序规则和代码路径提示。
- **保真度**：603 个崩溃镜像交给真实内核恢复，恢复写序列和磁盘内容与离线模型逐字节一致。

```bash
python3 scripts/stage8.py run --archive docs/validation/stage8-YYYYMMDD
```

```bash
python3 scripts/stage8.py replay docs/validation/stage8-20261218
```

`replay` 不需要 QEMU，在任何系统上用归档轨迹重算全部判定并与归档结果比对。

## 写屏障实验：一条负载，四个断电点

用同一批实录对比 16 种提交屏障组合。程序自动找到一条含 16 次块写的短负载，用 4 次二值测试区分所有组合。在生成的 `report.html` 中可以切换屏障、查看反例，也可以从测试结果反查组合。[实验设计、复现步骤与适用范围](docs/barriers.md)

```bash
python3 scripts/barriers.py docs/validation/stage8-20261218 --verify --out results/barriers
```

## 第一至七阶段

第一阶段：未修改的官方 xv6 基线、环境搭建、完整 usertests 回归。
第二阶段已实现确定性块写完成点注入、恢复重放及检查脚本，完成本机 WSL2/QEMU 验收：正常版本 16 个注入点通过，植入缺陷版本检出 3 个失败点，见 [docs/stage2.md](docs/stage2.md)。新增固定 create/write 用例的反例自动缩减脚本。

第三阶段已补充故障分类、每类最短写入前缀定位及复现证据输出，已对第二阶段保存的镜像完成哈希及恢复结构复核，见 [docs/stage3.md](docs/stage3.md)。

第四阶段扩展文件删除、创建目录和删除空目录用例，加入目录父子关系及链接数检查，并提供七个合法候选的崩溃回归与反例缩减套件，见 [docs/stage4.md](docs/stage4.md)。在 Linux/WSL 中运行 `python3 scripts/stage4.py`。

2026-12-17 第四阶段本机 WSL2/QEMU 验收通过：211 个崩溃点、14 个控制组，正常版本 100/100 点通过，植入缺陷版本检出 24 个失败点、4 类故障。结果见 [验收汇总](docs/validation/stage4-20261217/suite.json)；不代表发现原生 xv6 新 Bug。

## 运行

第七阶段提供可移交 ZIP 证据包，支持打包前校验、解包前安全检查与接收端完整性复核。使用 `python scripts/stage7.py pack` 和 `verify`，完整命令见[第七阶段说明](docs/stage7.md)。CI 会生成可下载的证据包 artifact。

第六阶段已加入独立证据包校验、文件增删与篡改回归，并接入 CI。执行 `python scripts/stage6.py --source docs/validation/stage4-20261217 --report docs/validation/stage5-20261218/report.json`，见 [第六阶段说明](docs/stage6.md)。

第五阶段已加入归档证据复核、Markdown/JSON 实验报告与 GitHub Actions。执行 `python scripts/stage5.py --output results/stage5` 生成报告，见 [第五阶段说明](docs/stage5.md)。本轮为历史归档复核，未重新执行 QEMU。

在 Linux/WSL 2 中，从仓库根目录运行：

```bash
python3 scripts/baseline.py
```

默认单核、128 MiB、完整 usertests、900秒超时。结果保存至 results/。
每次复制磁盘到临时目录，结束后清理副本；此脚本不用于保留崩溃现场。
手动运行过 xv6 后，先执行 `make -C xv6 clean` 再做正式基线测试，以重建镜像。

交互运行：`cd xv6` 后执行 `make qemu CPUS=1`，Ctrl-a 然后 x 退出。

## 目录与来源

- xv6/：git subtree 导入，保留上游提交历史和原始 LICENSE。
- UPSTREAM_COMMIT：固定上游提交。
- scripts/baseline.py：自动编译、启动及测试，记录工具版本和日志。
- crashlab/、scripts/stage8.py、workloads/clrun.c：第八阶段引擎、入口与客户机负载解释器。
- docs/setup.md：安装与复现说明。
- docs/stage1.md：验收记录和下一步。

上游：https://github.com/mit-pdos/xv6-riscv ，分支 riscv。
课程：https://pdos.csail.mit.edu/6.1810/ 。
上游已有日志恢复、孤儿文件恢复和 test-xv6.py 崩溃测试，不属于本队贡献。
本项目新增部分聚焦确定性注入、检查判据、自动诊断与最小反例。
usertests 通过不证明崩溃一致性。
根目录 LICENSE 适用于新增部分，原始 xv6/LICENSE 需保留。

## 许可

- 源代码按 MIT 许可，见 [LICENSE](LICENSE)。`xv6/` 来自 MIT xv6-riscv，沿用其 MIT 许可。
- 文档按 CC BY-SA 4.0 发布，见 [LICENSE-docs](LICENSE-docs)。范围是 `xv6/` 以外的 Markdown 文档、实验指导书、实验单、演示页面里的文字与图示，以及演示视频。
- 页面内嵌的 Noto Serif SC 与 Tinos 字体子集按 SIL OFL 1.1，见 [docs/fonts/OFL.txt](docs/fonts/OFL.txt)。
