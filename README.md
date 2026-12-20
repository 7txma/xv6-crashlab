# xv6-crashlab

面向 xv6 文件系统的崩溃一致性验证与故障诊断。

## 第九阶段　从日志槽到设备槽位

操作系统何时可以复用一个 I/O 资源？[课堂实验](labs/stage9/README.md)先用 xv6 的日志轨迹验证持久化边界，再用虚拟加速卡验证设备重插和请求重试后的完成通知。提供题目、参考答案和离线交互演示。[实验设计与结果](docs/stage9.md)分别说明 Linux/QEMU 虚拟显示设备实测、GPU 掉卡模拟和昇腾 NPU 合成事件的适用范围。[AI 辅助记录](docs/stage9-ai.md)

```bash
python3 scripts/stage9_lab.py results/io-lab
python3 scripts/stage9.py run --out results/stage9-demo
python3 scripts/stage9.py replay docs/validation/stage9-hotplug
```

使用 Python 3.10 以上版本和标准库。打开 `results/stage9-demo/report.html`，在场景 01 的第 8 个事件比较只检查槽位与同时检查设备代次、请求轮次的结果。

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
