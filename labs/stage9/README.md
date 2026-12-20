# 系统何时才能复用一个 I/O 资源？

操作系统原理 · 文件系统与并发控制模块实验

同一编号在不同时间可能指向不同内容。事务甲把日志槽让给乙，设备甲把 PCI 地址让给乙。前者需要判断旧提交记录是否仍能被恢复程序读到，后者需要判断迟到的完成通知是否仍属于当前工作。请在两个实验中分别找出允许复用的条件。

## 准备

需要 Python 3.10 以上，仅用标准库。预计 60 至 90 分钟。建议先了解预写日志、异步 I/O、临界区和超时。实验中每个事件原子执行，事件到达顺序可以变化。无需物理加速卡或 QEMU。

如果拿到的是完整仓库，请在仓库根目录运行下列命令，进入生成的题目目录。已拿到独立题目版的同学直接从下一段开始。

```bash
python3 scripts/stage9_lab.py results/io-lab
cd results/io-lab/student
```

在题目目录中运行下列测试。初始实现有意保留错误，先记录失败输入，之后只修改 `crashlab/io_rules.py`。参考版位于并列的 `answer` 目录。Windows 可将 `python3` 换成 `python`。

```bash
python3 scripts/test_stage9_lab.py -v
```

## 实验一　日志槽能复用了吗？

一次 xv6 事务先把新数据写入日志槽，再写非空提交头，接着安装到原位置，最后清空日志头。恢复程序发现非空头时，会按头里的目的块号把槽里内容复制回去。易失写缓存允许已返回的写在断电时丢失。这里假设完成的 FLUSH 能使它之前的写持久化。

使用第八阶段的真实块写轨迹 `b0-r2-01.json.gz`，先创建文件 a，再写 24 字节。第 8 笔写清空旧头，第 9 笔写复用日志槽。假设第 9 笔保留而第 8 笔丢失，画出恢复程序将看到的头和槽分别来自哪个事务。

实现 `can_lose(sites, keep, cut, lost)`。参数含义如下。

| 参数 | 含义 |
| --- | --- |
| sites | 字典。键 w 表示第 w 笔块写后安排了 FLUSH，值 0 到 3 分别代表写槽后、写头后、安装后、清头后 |
| keep | 从左到右四个位置的开关。字符 1 表示保留该屏障 |
| cut | 在第 cut 笔写刚完成、其后的 FLUSH 还没执行时断电 |
| lost | 假定一起丢失的写编号，编号从 1 开始。若为空、越界或含已持久化的写则返回 False |

只判断这一组丢写是否可能发生。恢复后是否出现错误由另一套检查器判断。测试会从轨迹里实际移除对应的 FLUSH，在最近 8 笔写中独立枚举丢 1 或 2 笔，与学生实现逐组对照所有 16 种策略。

先填表再验证。相同一笔写在不同时刻的持久性可能不同。

| keep | cut | lost | 是否可能丢失 | 最后一个已完成的屏障覆盖到哪笔 |
| --- | --- | --- | --- | --- |
| 1111 | 8 | 8 | 待填 | 待填 |
| 1111 | 9 | 8 | 待填 | 待填 |
| 1110 | 9 | 8 | 待填 | 待填 |

```bash
python3 scripts/test_stage9_lab.py StorageTests -v
```

## 实验二　旧完成通知能交给新请求吗？

设备重新插入或复位时，槽位编号可以保持不变，设备代次 `generation` 会增加。每轮同步计算被取消后，幸存设备也可能立即参加重试，轮次 `attempt` 随之变化。每轮的成员固定，最早返回的局部结果暂存，只有全组完成才发布一步。

实现只读判据 `classify(slot, generation, attempt, current_generation, active)`。前三个值来自通知，后两个来自协调器。按下列优先级返回字符串，不得修改任何对象。

| 条件 | 返回值 |
| --- | --- |
| 通知的设备代次与当前代次不符 | `stale-generation` |
| 没有活动轮次、轮次不符或槽位不在本轮成员中 | `stale-attempt` |
| 同一槽位在这一轮已经交过结果 | `duplicate` |
| 其余有效完成通知 | `accept` |

`active` 可能为 `None`。活动轮次的 `number` 是轮次号，`members` 以槽位为键记录成员代次，`results` 以槽位为键存放已接收结果。先考虑两个容易混淆的时序。

1. 只有一张卡。提交请求后掉卡，新卡回到同一槽位，旧卡的结果随后返回。此时新卡尚未完成任务。
2. 两张卡同时工作。一张卡掉线，另一张立即参加重试，随后收到自己上一轮的通知。只检查设备代次能否识别这一条？

```bash
python3 scripts/test_stage9_lab.py CompletionTests -v
python3 -m unittest discover -s scripts -p 'test_stage9*.py' -v
python3 scripts/stage9.py run --out results/demo
python3 scripts/stage9.py replay docs/validation/stage9-hotplug
```

打开 `results/demo/report.html`。在场景 01 的事件 7、8、9 之间来回切换，记录轮次、代次和已提交步。再查看场景 02 的事件 10、11。说明每次拒绝的理由，给出一个“槽位和代次都相同，仍应拒绝”的例子。

## 拓展与交付

比较场景 06 和 07 的事件 12。只改变复位范围，观察可立即重试的成员数。再修改 `workloads/stage9-ascend.json` 的副本，延后一次成功采样。尝试在缺少健康证明时上线，记录错误所在的事件序号。此处所有昇腾输入均为合成数据，不连接硬件。

```bash
python3 scripts/stage9.py run --scenario workloads/stage9-ascend.json --out results/ascend
```

提交两个函数、实验一的表格、实验二的两条时序、测试输出及一段局限性分析。分析应说明为什么 FLUSH 不能解决迟到通知，为什么版本号不能使写缓存持久化。能区分“模型枚举”“Linux 虚拟设备观察”和“真卡实验”的证据范围，也是本实验的目标。

## 实验来源

基于 CrashLab 第八阶段的 xv6 归档和写屏障研究。上游为 [MIT xv6-riscv](https://github.com/mit-pdos/xv6-riscv/tree/fa2ddcb7ca87a77af579380a6eafd5aff163b44f)，版本见 `UPSTREAM_COMMIT`。项目代码和 xv6 的原始许可分别见 `LICENSE` 与 `xv6/LICENSE`。归档只取本题所用镜像与轨迹。第九阶段的 AI 辅助记录见 `docs/stage9-ai.md`。
