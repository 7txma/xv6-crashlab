# 第三阶段：故障分类与复现证据

新增 `scripts/stage3.py`，读取第二阶段实验目录，对齐控制组和各崩溃点的写入轨迹，要求注入点覆盖完整，再按检查器错误归类。对每一类故障穷举查找最短写入前缀，不假设失败关于注入点单调，因而不使用二分查找。

```bash
python3 scripts/stage3.py results/<实验目录> --verify-images --output results/diagnosis.json
```

默认只分析归档轨迹；`--verify-images` 额外核对所有原始崩溃镜像 SHA-256，并重新运行恢复镜像的结构检查器。此步骤不会再次启动 QEMU；内容检查和启动失败仍依赖实验记录。输入报告和镜像需要来自可信的本地实验。

输出包含故障类别、全部失败点、每类最早失败前缀、写入块序列、原始镜像哈希、实验内核及初始镜像哈希、客户机复现命令。复现命令需使用对应插桩内核，从原始初始镜像的新副本启动；恢复只使用崩溃镜像副本。

2026-12-13 对第二阶段已保存的完整镜像复核：34 个注入点、3 个失败点，分为两类。inode 不可达的最短前缀为第 6 次写完成；位图不一致的最短前缀为第 15 次写完成（同类另见第 16 点）。两个代表现场的已提交日志条目数为零，与 early-clear 植入缺陷过早丢失恢复信息相符。这是已知缺陷的诊断线索，不是对原生 xv6 根因的独立证明。结果见 [diagnosis.json](validation/stage3-20261213/diagnosis.json)。

操作序列缩减使用第二阶段补充的 [reduce_case.py](../scripts/reduce_case.py)。本阶段的前缀定位与操作数最小化是两个不同维度；第三阶段验收只支持固定 create/write 用例及当时的检查错误类别。第四阶段新增有限的删除与目录用例及目录错误分类，见 [stage4.md](stage4.md)，仍不宣称实现任意系统调用序列的通用缩减器或自动根因证明。

第二阶段补充验收完成后，对新实验的仅创建组（17 点）和完整组（34 点）再次完成镜像哈希、轨迹覆盖及恢复结构复核。结果分别见 [reduced-diagnosis.json](validation/stage3-20261213/reduced-diagnosis.json) 和 [full-diagnosis.json](validation/stage3-20261213/full-diagnosis.json)，最短前缀与缩减结论一致。新完整组位图故障块为 1035，随用户程序增大而移动，故障分类不依赖固定块号。

宿主验证：`python -m unittest discover -s scripts -p 'test_stage*.py' -v`。
