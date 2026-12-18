# 第六阶段：证据包完整性校验与篡改回归

本阶段按确认的范围新增独立命令 `scripts/stage6.py`，以先前保存的第五阶段 JSON 清单为基准检查交付证据，然后重新执行第五阶段语义复核，并比对 JSON 全部字段与 Markdown 报告。

## 运行

在仓库根目录使用 Python 3.10 及以上：

```bash
python -m unittest discover -s scripts -p 'test_stage*.py' -v
python scripts/stage6.py --source docs/validation/stage4-20261217 --report docs/validation/stage5-20261218/report.json
```

`--report` 指向已保存的 JSON；同名 `.md` 必须存在。成功输出 JSON 摘要，失败退出码为 1。命令只读输入，不更新清单或覆盖报告。输出文件数、211 个崩溃点、14 个控制组以及所用报告的 SHA-256。

校验拒绝文件缺失、额外文件、内容哈希变化、不安全的相对路径、无效摘要、重复 JSON 键和证据中的符号链接（Python 3.12 及以上还检查 Windows junction）。重新计算报告可检出报告字段变化，以及更新清单后仍违反既有实验判据的证据。Markdown 必须与复算结果一致。

回归覆盖正常归档、文件修改/删除/新增、路径越界、报告和 Markdown 改动、重新计算摘要后的无效控制组、重复键和命令行失败退出。GitHub Actions 同时检查已提交的历史报告与新生成报告；手动 QEMU 作业也在生成报告后执行校验。

## 信任边界与验收

保存的清单是比对基准，需要通过可信提交或独立保存的副本取得。如果攻击者同时替换证据、清单以及一致的报告，本命令不能证明实验真实性；它不是数字签名，也不重放 QEMU 或验证未归档镜像。单核、串行、原子块写和按序保留等实验限制继续适用。

本轮为 Windows 宿主回归和历史归档复核；WSL 返回访问拒绝，未重新执行 QEMU。32 项测试通过，独立校验通过 471 个文件；见[验收记录](validation/stage6-20261218/validation.md)。已知缺陷版的失败仍属于 early-clear 植入缺陷，不代表发现原生 xv6 新 Bug。
