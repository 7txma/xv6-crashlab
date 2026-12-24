# 复核手册　如何把一条结论追到一条原始记录

[首页](../README.md) · [实验设计](stage10.md) · [归档](validation/stage10-reuse/) · [命令入口](../scripts/stage10.py)

从项目根目录运行。默认只需 Python 3.10 或更新版本的标准库。Windows 可把 `python3` 换成 `python`。下文的输出目录都应事先不存在。重复试验时换新名称。请勿在 `docs/validation/` 内生成结果。

## 最短核查路线

```bash
python3 scripts/stage10.py replay docs/validation/stage10-reuse
python3 scripts/stage10.py bytes --clear 76 --offset 7168
python3 scripts/stage10.py witness --clear 76 --out results/w76
python3 -I -B results/w76/verify_witness.py
```

前三条从工程读取证据。第四条可把 `w76/` 拿到没有仓库的电脑运行，工作目录任选。正常和暂停读回都应与参考一致，提前组第一个错误偏移为 7168，共 1019 个不同字节。最后有 `W 77 log slot 3 -> home 1010 -> d/a offset 7168`。用 `--clear 64` 和另一个新目录可复核 A。

单案目录中的 `case.json` 保留基础盘摘要、各条件中断盘和恢复后摘要、两份原始采集文件摘要。`base.img.gz` 和 `trace.json.gz` 来自第八阶段。三组文件按 `normal`、`held` 和 `early` 命名。

| 后缀 | 实际内容 |
| --- | --- |
| `.recovery.log` | 合成输入启动到恢复完成时的全部串口，含每次实际恢复写的块号和数据 |
| `.read.log`、`.bin` | 另一次启动执行 `cat d/a` 的原始串口和提取的完整二进制文件 |
| `.cut.log`、`.stock.log` | 暂存清头写的首次运行，以及从原盘启动上游内核的第二次运行 |

[独立脚本](../labs/stage10/verify_witness.py) 只使用标准库，按 [fs.h](../xv6/kernel/fs.h) 解出超级块、64 字节 inode、直接块与目录项。它从根目录逐层查到 `d/a`，重放 [log.c](../xv6/kernel/log.c) 中的安装顺序，从 `clrun.c` 的算法重算应写入的数据。它还另从第一次虚拟机实际写出的全部 `CL_W` 重建中断盘，核对第二次的恢复目标和读取。它只支持这两例直接块小文件，不承担完整结构检查、合法事务枚举或来源认证。原始串口可能包含 NUL 和不可打印字符，请勿以文本模式重新保存。

## 复核范围

| 文件或输入 | 能独立计算什么 | 仍需依靠什么 |
| --- | --- | --- |
| [第八阶段轨迹](validation/stage8-20261218/traces/)与报告 | 检查基础盘、种子和脚本。按写序号和屏障位置两种办法合成输入。重放安装，重算结构与事务判据 | 录制时 QEMU 的行为以归档为准 |
| [results.json](validation/stage10-reuse/results.json) | 全部试验条件、旧通知消融、边界、错误类别、最小诊断对照及计数 | 只覆盖给定种子和故障模型 |
| [recovery.json](validation/stage10-reuse/recovery.json) | 核对输入身份、预测恢复块序列和最终磁盘摘要、结构与统计 | 旧版没有逐次保存完整串口或所有镜像。实测写入一致的标记只能与预测和新采集交叉检查 |
| [boot.json](validation/stage10-reuse/boot.json) | 与恢复组配对，核对成功启动的摘要、数量、panic 所在记录与原有错误文本摘要 | 到达 shell 和 panic 均是观测，离线结构检查不能推出具体 panic 原因 |
| [reads.json](validation/stage10-reuse/reads.json) | 按参考模式和恢复模型预测文件，比较原有长度、摘要、首差、分块数量和局部样本 | 原始六次读回只存摘要与节选。无法反推出当时的全部字节。新采集属于独立重复 |
| [protocol-v1.json](validation/stage10-reuse/protocol-v1.json) | 重建各策略有限图、固定输入、诊断树、重建代价、变异反例、共享复位域组合 | 不涉及真实硬件通知、时间分布或吞吐量 |
| [spin-v1.json](validation/stage10-reuse/spin-v1.json) | 独立 Promela 模型的 3,240 条转移逐项对齐，检查下降条件、公平选项、反例类型和轨迹 | 无限路径的重新搜索需要 SPIN 与主机 GCC。见[模型复验](stage10-formal.md) |
| [capture-v1.json](validation/stage10-reuse/capture-v1.json) | 从完整串口重解析恢复写号和每块数据、启动与失败类型、六份 `cat` 内容。全字节比较 | 最终磁盘采集时全量比较。离线从轨迹重算摘要，对照采集时的摘要 |
| [gate-v1.json](validation/stage10-reuse/gate-v1.json) | 重算 C 探针源码与输入表摘要。按事件重放控制器。对比每步状态、每次实际 FLUSH 与写入的时机和内容 | 使用直接同步盘，清头写已经在盘上。注入的是控制器可见的通知 |
| [powercut-v1.json](validation/stage10-reuse/powercut-v1.json) | 核对暂存块内容、发出写、回写顺序、逐步决定、原版内核目的块、启动和八份完整 `cat`。两次磁盘摘要与独立模型相符 | 实验驱动模拟单块易失缓存，真正的盘是虚拟块设备。上游恢复输出仅列目的块 |

前三类老观测与 `results.json` 的四份文件逐字节保留。新采集只写到新文件。区分“当时观察到什么”“根据模型应得到什么”“本次复验是否重现”三种表述。离线 `replay` 从不启动虚拟机。验证已保存字节的一致性，无法认证最初的操作者、编译过程或设备来源。

## 如何配对和计数

- **样本主键**　以种子文件名、清头写序号和条件定位，辅以 `trial`、输入 SHA-256。不同实验可对应同一份盘，不能用摘要代替试验身份。W 从 1 开始，只数写。`trace.ev` 含 FLUSH。文件偏移、`trial` 和 JSON 数组下标从 0 开始。客户机试验编号 `id` 从 1 开始。
- **旧三组**　13 条种子、59 个事务、46 个跨事务边界，11 条种子有边界。每个观察点 138 次，104 份不同输入。提前组 46 次中仅 37 份不同输入。16 次 panic、28 次可启动但结构失败、2 次结构正常但事务语义失败。后三者合计 46，与 44 次结构失败加 2 次语义失败相容。
- **独立合成镜像再启动**　46 × 4，共 184 份试验输入，134 份不同镜像。184 次在恢复完成时停机。另 184 次观察启动，其中 168 次进入 shell、16 次 panic。再单独启动读取 6 次，共 54,216 字节。三个入口共 374 次启动。
- **直接同步盘的控制器**　180 次启动，1,178 个步骤。166 组符合契约，另 14 组故意破坏契约。没有把这 14 组加入安全判据的分母。
- **暂存清头再同盘重启**　184 组，每组两个独立的 QEMU 进程，共 368 次启动。共 1,426 个控制步骤，第二次启动读文件 8 次，共 72,288 字节。这 8 次已包含在第二次启动中。中断盘去重后为 134 份，与合成实验是相同输入条件。
- **合计**　交付的这三份采集记录包含 `374 + 180 + 368 = 922` 次启动。它们复用基础镜像、脚本和边界。这个数字表示工作量，不是独立样本数。历史运行、复采和离线投影不并入。协议图中的一条边、一条通知、一次放行、一份镜像不能互相换算。

### B 的索引示例

具体来源是 `b0-r2-12.json.gz` 的 W76，`trial=45`。整条轨迹中 10,000 字节文件所在的最后两个合法事务状态有目录差别。按以下顺序复核。

| 查哪里 | 得到的事实 |
| --- | --- |
| `results.json` 的 `trials[45]` | W76 清空头，紧随的 W77 复用槽 |
| `recovery.json` 和 `boot.json` 的 `observations[137]` | 提前组的输入身份、目的块和启动状态 |
| `reads.json[5]` | 原先保存的 1019 个不同字节和首处偏移 7168 |
| `capture-v1.json` 的 `reads[5].serial` | Base64 内有六次读取中的最后一次完整字节流。截取命令回显之后、固定结束标志之前的 10,000 字节 |
| `gate-v1.json` 的 `runs[123]` | 编号 124，直接同步盘。误收同键旧回包并写块 3，清头已在盘 |
| `powercut-v1.json` 的 `runs[182]` | 编号 183，暂存清头。相同的 C 控制步骤，随后旧头使原版内核把块 3 安装到 1010 |
| `report.json` 的 `examples[1].lineage` | 目的块 1010 对应 `d/a` 的第 7 块。W77 新槽内容本应成为目录块 1001。5 个偏移碰巧相同 |

`capture-v1.json` 的 `serial` 和 `powercut-v1.json` 的 `restart_serial` 是标准 Base64。`gate-v1.json` 的 `zlib_serial` 与 `powercut-v1.json` 的 `cut_serial` 先 zlib 压缩再 Base64。解析时严格限制单个压缩流，拒绝截断和尾随数据。`CL_W` 的十六进制去掉了尾部零，恢复为 1,024 字节后逐字节比较。`CL_BUF` 只表示实验驱动暂存，不能当作完成的磁盘写。

## 检查错误能否暴露

[清单](validation/stage10-reuse/manifest.json) 的 SHA-256 固定在 [archive.py](../crashlab/reuse/archive.py)。清单自身绑定 15 份输入、9 份归档、旧元数据及逐次新观测。复核检查目录成员、普通文件、大小、UTF-8、重复键、数字、值类型、列表顺序和计数。能够定位到记录时先报字段路径，再检查整文件摘要。若程序和清单也同时被替换，仅靠这个自检不能证明发行来源。

以下测试在临时副本翻转字节，自动核对命令非零退出、错误定位和文件未被改写。测试结束后自动移除临时目录。无需自己改动正式证据。

```bash
python3 -m unittest discover -s scripts -p 'test_stage10.py' -v
```

| 受控改变 | 应定位的位置 |
| --- | --- |
| 旧样本第九个字节 | `reads.json[2].actual_sample[8]` |
| 新串口中不在旧节选范围的字节 | `capture-v1.json.reads[5].payload` 的字节 9000 |
| 把内核决策第一步改为另一序号 | `gate-v1.json.runs[0].gate[1]` |
| 取消暂存，或把 FLUSH 挪到写回之前 | `powercut-v1.json.runs[0].buffered` 或 `.gate` |
| 改变上游内核的目的块或文件内容 | `powercut-v1.json.runs[182].restart.destinations` 或 `.cat` |

若只报文件摘要错误，先检查换行、编码和 Git 属性。`*.gz binary` 和归档 JSON、日志、Markdown 的 LF 规则见 [.gitattributes](../.gitattributes)。不要为通过复核重新生成旧数据摘要，也不要让编辑器保存原始串口。新证据应单独保留并注明版本和工具链。外部重新采集允许合法的内核摘要与版本变化，仍须通过结构、完整内容和行为检查。

## 不运行 QEMU 的全部入口

```bash
python3 -m unittest discover -s scripts -p 'test_stage*.py' -v
python3 scripts/stage8.py replay docs/validation/stage8-20261218
python3 scripts/barriers.py docs/validation/stage8-20261218 --verify
python3 scripts/stage9.py replay docs/validation/stage9-hotplug
python3 scripts/stage10.py replay docs/validation/stage10-reuse
python3 scripts/stage10.py run --out results/stage10
python3 scripts/stage10_lab.py results/stage10-lab --check
```

`run` 输出 `report.md`、`report.json` 和完全自包含的 `report.html`。`labs/stage10/demo.html` 是同版可直接打开的快照。测试比较新报告与快照。改动页面文字后，用 `scripts/webfont.py` 重新嵌入字形，否则新字会退回系统字体。无浏览器可用 `bytes`、`trace`、`faults`、`domain`、`witness` 和 Markdown。完整原始串口仍在归档内，网页为可读性截去了长块数据。

`--check` 在工程外的空目录运行刚导出的学生版与答案版。学生版初始必须恰好有六个指定断言失败，另四项通过，无运行错误。学生完成后只需要通过十项公开测试。答案版另有五个迁移测试。不要向学生分发参考实现或含完整诊断结果的主工程。

## 现场生成新的时序

```bash
python3 scripts/stage10.py plan --rule both --tags 2 --steady submit good submit
python3 scripts/stage10.py plan --rule both --tags 2 submit reset
python3 scripts/stage10.py trace --rule both --tags 2 submit good submit good submit old:0:0
```

`plan` 从一段已有输入计算最短误收后缀和合法服务对照。`--steady` 只禁止在**后缀**中取消或重建。`shortest_suffix` 为 `null` 表示从此处无法在给定约束下误收，为 `[]` 表示前缀的最后一步已误收。`service` 为空表示路径已终止。达到误收后不能再接事件。没有在途请求时不能选择 `good`，因为可达图只枚举实际可送达的成功。固定脚本回放还定义了没有请求时的空服务机会。在两种语义下空机会都不会产生回包。

`report.json` 的 `continuations[编号数][策略]` 保存从空队列开始按广度优先编号的 `nodes`。每个状态的 `arcs` 将可选事件映射为动作与下一状态号。−1 表示误收终点。`unrestricted`、`steady` 按状态号给出两种最短距离。两组表在生成报告时重建，与已复核的各图规模、误收边和初始反例交叉校验。详见[推导](stage10.md#换一个起点还差几步会误收)。

网页“自拟时序”可从任一可达状态开始，撤销操作或换规则从头重放。若换规则后有输入无法投递，保留原时序，报告出错位置。导出的操作记录 `custom` 保存最后一条时序和搜索条件。用户主动搜索过才记录 `shortest_suffix`。命令行给出同一条时序的复算方式。自拟时序未指定目标事务，不能把这次模拟当作内核测量。

## 可选的全新虚拟机采集

在 Linux 或 WSL 的可写目录运行。需要 Python、Make、Perl、主机 GCC、RISC-V GCC 与 binutils、`qemu-system-riscv64`。可以用 `riscv64-unknown-elf-` 或 `riscv64-linux-gnu-` 前缀。两者并存时可在运行前设置环境变量 `TOOLPREFIX`。Ubuntu 的软件包示例见[工作流](../.github/workflows/validation.yml)。临时文件系统需支持 QEMU 的 `cache=directsync`。本机无这些依赖时使用上面的离线入口。

```bash
python3 scripts/stage10.py capture --jobs 2 --out results/check-guest
python3 scripts/stage10.py gate --jobs 2 --out results/check-gate
python3 scripts/stage10.py powercut --jobs 2 --out results/check-power
python3 scripts/stage10.py replay docs/validation/stage10-reuse --capture results/check-guest/capture-v1.json --gate results/check-gate/gate-v1.json --powercut results/check-power/powercut-v1.json
```

三条采集命令先验证本版输入，只在新建临时树构建，使用私有文件镜像。每台虚拟机 1 个 CPU、128 MiB 内存，进程并发数可设 1 到 8，慢机器建议从 1 开始。没有传入真实块设备的选项。最后一条不启动 QEMU，可只使用其中一个检查开关。输入不符时保留错误原因，换新目录复验。

本版交付记录使用 QEMU 8.2.2、RISC-V unknown-elf GCC 13.2.0。另一次用 RISC-V Linux GNU GCC 13.2.0 重建。三个文件中内核摘要发生变化，所有 `recovery`、`boot`、`reads`、`runs` 数组逐项一致。不同发行版或不同 QEMU 版本可能改变控制台文本或错误结果，若观测不同应保留新证据定位原因。以上均未操作宿主机物理设备，也没有重新实测第九阶段的 x86 显示设备热插拔。
