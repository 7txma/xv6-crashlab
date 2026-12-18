# 第七阶段：可移交证据包

按确认的范围，新增 `scripts/stage7.py`，将已校验的归档证据与第五阶段报告打包为 ZIP，供接收方独立复核。无需安装第三方 Python 包，支持 Python 3.10 及以上。

## 打包与接收

从仓库根目录执行：

```bash
python scripts/stage7.py pack --source docs/validation/stage4-20261217 --report docs/validation/stage5-20261218/report.json --output results/stage7/evidence.zip
python scripts/stage7.py verify results/stage7/evidence.zip
```

包内仅包含 `evidence/` 下的证据文件，以及 `report/report.json` 和 `report/report.md`。打包前执行第六阶段校验，生成后再实际读取 ZIP 复核，通过后才复制到输出路径。输出必须不存在且位于源证据目录外。文件顺序、时间戳和权限固定，相同输入在同一 Python/zlib 环境下生成相同字节；不同压缩库版本之间不承诺 ZIP 哈希一致。

接收端先检查全部条目元数据，再写入自动清理的临时目录，最后执行第六阶段的文件集合、SHA-256、语义与报告一致性校验。不会向接收方指定的目录解包。成功打印 JSON（含 ZIP SHA-256），失败退出码为 1。

解包前拒绝绝对路径、父目录跳转、Windows 驱动器及特殊文件名、反斜杠、大小写重名、文件/目录冲突、符号链接、显式目录条目和加密条目。限制为 2048 个文件、单文件解压后 64 MiB、总计 256 MiB；本格式用于轨迹证据，不用于交付完整磁盘镜像。ZIP 的 CRC 检查和第六阶段的摘要复核会进一步检查内容。

## CI 与验收

GitHub Actions 的宿主作业生成并复核 `results/stage7/evidence.zip`，随 `evidence-report` artifact 上传。手动 QEMU 作业同样打包并复核新实验的证据，随 `fresh-qemu-evidence` artifact 上传。工作流成功与否以 GitHub 上的实际执行为准。

回归命令：

```bash
python -m unittest discover -s scripts -p 'test_stage*.py' -v
```

覆盖打包复核、相同输入重复打包、拒绝覆盖已有文件、路径与链接异常、大小限制、证据篡改/缺失、报告缺失和损坏 ZIP。本轮记录见[验收目录](validation/stage7-20261218/validation.md)。

包内清单与 ZIP 摘要不是数字签名，接收方仍需通过可信提交或独立渠道核对基准。能同时替换证据与一致报告的攻击者不在此完整性检查的证明范围内。该流程不重跑 QEMU，不证明未归档磁盘的恢复正确性；实验模型及 early-clear 植入缺陷的限制继续适用。
