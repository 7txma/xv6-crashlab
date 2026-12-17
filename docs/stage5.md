# 第五阶段：实验报告与可复现交付

仓库此前没有第五阶段规格，本阶段按“实验报告与可复现交付”实现：复用第四阶段实验，不新增故障模型。

## 统一验收

Windows Python 或 Linux Python 3.10 及以上，从仓库根目录运行：

```bash
python -m unittest discover -s scripts -p 'test_stage*.py' -v
python scripts/stage5.py --output results/stage5
```

输出目录必须尚不存在。脚本重新检查七个 workload、14 个控制组的完成与恢复标记、211 个崩溃点的轨迹前缀覆盖、诊断与源报告哈希、最小反例和套件汇总的一致性。任一检查失败返回非零，不生成通过报告。输出 Markdown 表格和带输入 SHA-256 清单的 JSON。

这属于归档证据复核，不是重新运行虚拟机或验证未归档镜像。控制组的磁盘结构检查结果仍依赖第四阶段执行记录；清单用于后续比对，不是对原始实验真实性的独立证明。

## 全新 QEMU 实验

在已按 [setup.md](setup.md) 安装工具的 Linux/WSL 中运行：

```bash
python3 scripts/stage4.py --archive results/fresh-evidence
python3 scripts/stage5.py --source results/fresh-evidence --output results/fresh-report
```

第四阶段会从新镜像执行控制组与全部注入点，并核对镜像哈希和恢复后结构；第五阶段负责交付报告。可用 `baseline.py` 单独执行完整 usertests。新镜像的块号和哈希可能变化，不要求与历史实验逐字相同。

GitHub Actions 在 push 和 PR 时执行宿主回归与归档复核，报告作为 artifact 上传。在 Actions 的 CrashLab validation 页面手动运行并勾选 qemu，可执行完整新实验。该作业的结果以实际运行日志为准，不能将工作流文件存在视为 QEMU 已通过。

## 本轮验收

归档复核报告见 [report.md](validation/stage5-20261218/report.md)。本轮在 Windows 上运行宿主测试和证据复核；WSL 访问被拒绝，未重新执行 QEMU。实验数值源自 2026-12-17 的第四阶段归档：正常版 100/100 点通过，植入缺陷版 111 点中检出 24 点失败、四类故障。

模型仍为单核串行、块写原子和按序保留，不涵盖撕裂写、重排、多核或恢复期间再次崩溃；不声称发现上游 xv6 新 Bug。
