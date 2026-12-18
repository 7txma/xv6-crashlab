# 阶段七验收记录

日期：2026-12-18；Windows，Python 3.12.10。

打包与接收端复核命令：

```bash
python scripts/stage7.py pack --source docs/validation/stage4-20261217 --report docs/validation/stage5-20261218/report.json --output docs/validation/stage7-20261218/evidence.zip
python scripts/stage7.py verify docs/validation/stage7-20261218/evidence.zip
python -m unittest discover -s scripts -p 'test_stage*.py' -v
```

交付物：[evidence.zip](evidence.zip)，167592 字节。接收端复核 PASS，包含 473 个 ZIP 条目（471 个证据文件与 2 个报告），复核 211 个崩溃点、14 个控制组。完整摘要见 [bundle-check.json](bundle-check.json)。

ZIP SHA-256：`1fe20695c0bcf95a96b1698f5704255bda11c365ca41fe9654f0bb9e0518ef4d`。

宿主回归 38 项全部通过（70.028 秒），涵盖前六阶段与新增的 6 项证据包测试，包括重复打包字节一致、拒绝覆盖已有输出、危险路径与链接、解压大小上限、证据改动和缺失、报告缺失及损坏 ZIP。

本轮没有运行新 QEMU 实验。以上为历史归档的交付与完整性复核，不是新磁盘恢复结果。包内报告和此处摘要都不是数字签名；真实性依赖可信基准。
