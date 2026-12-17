# 第五阶段实验交付报告

验证模式：归档轨迹复核。未重新执行 QEMU，未复核未归档的磁盘镜像。

共 211 个崩溃点、14 个控制组。

| 用例 | 版本 | 崩溃点 | 失败点 |
| --- | --- | ---: | ---: |
| empty | normal | 0 | 0 |
| empty | early-clear | 0 | 0 |
| create | normal | 8 | 0 |
| create | early-clear | 9 | 1 |
| create-write | normal | 16 | 0 |
| create-write | early-clear | 18 | 3 |
| create-unlink | normal | 16 | 0 |
| create-unlink | early-clear | 18 | 3 |
| create-write-unlink | normal | 26 | 0 |
| create-write-unlink | early-clear | 29 | 6 |
| mkdir | normal | 12 | 0 |
| mkdir | early-clear | 13 | 4 |
| mkdir-rmdir | normal | 22 | 0 |
| mkdir-rmdir | early-clear | 24 | 7 |

## 有限候选集中的最小反例

| 故障类别 | 操作 mask | 操作数 | 写完成前缀 |
| --- | ---: | ---: | ---: |
| bitmap-mismatch | 3 | 2 | 15 |
| directory-links | 8 | 1 | 11 |
| directory-parent | 8 | 1 | 8 |
| unreachable-inode | 1 | 1 | 6 |

模型限制：单核、串行、1024 字节块写原子且按序保留；不覆盖撕裂写、重排、设备缓存丢失和恢复中再次崩溃。

失败来自 early-clear 已知植入缺陷，不代表发现上游 xv6 新 Bug。

JSON 清单保存输入证据的 SHA-256，供后续比对；清单本身不是数字签名或独立真实性证明。
