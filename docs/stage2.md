# 第二阶段：确定性崩溃实验

已实现实验代码，并于 2026-12-10 在本机 WSL2 Ubuntu 完成真实 QEMU 验收。此前沙箱内无法看到发行版，被误判为未安装；在沙箱外执行 WSL 命令后确认工具链完整。

本次正常版本 16/16 个写完成点通过；early-clear 缺陷版本共 18 个完成点，其中第 6 点检出不可达的已分配 inode，第 15、16 点检出块 1034 的位图不一致，其余 15 点通过。两个无截断控制组均通过内容及结构检查。总体 report.status=PASS 表示正常组通过且成功检出植入缺陷，不表示所有缺陷截断均安全，也不表示发现了原生 xv6 Bug。

工具版本：QEMU 10.2.1、riscv64-linux-gnu-gcc 15.2.0、Python 3.14.4。结果与原始启动日志归档于 [validation/stage2-20261210](validation/stage2-20261210/report.json)。完整镜像及构建日志在本地 results/stage2-20261210-140218-089069；归档 JSON 的 crash_image 路径相对此本地实验目录。

## 运行与结果

按 setup.md 安装 Linux 工具链，在仓库根目录运行：

```bash
python3 scripts/stage2.py
```

脚本复制 xv6 到 results/stage2-*/build 后清理、编译，所有插桩只作用于副本；官方源码和第一阶段基线保持原样。每次实验从同一个新建镜像开始，使用单核、128 MiB、串行 workload。先跑无崩溃控制组取得写序列，再穷举每个写完成点；每个截断必须与控制序列前缀一致，否则中止。

结果目录保存 build.log、每次启动串口日志、控制镜像、原始崩溃镜像、恢复镜像和 report.json。原始崩溃镜像记录 SHA-256，重启只使用恢复副本，不重新 mkfs。目录可能占用较多空间，脚本不会自动删除现场。report.status=PASS 要求正常版本所有截断通过，且缺陷版本至少一个截断失败；错误另存 error.json，进程返回非零。镜像本身仅本地保存，results 不入库。

## 注入与模型

测试专用 crashctl 系统调用在 workload 开始时复位计数并启用注入；开机恢复与 shell 启动写不计入。在 virtio 完成中断检查状态成功后，按完成的写计数。到达目标时持有磁盘锁、关闭中断并停止，阻止下一个请求提交；宿主看到 CL_STOP 才结束 QEMU。目标为 0 时仅计数。

只支持单核串行请求，假定 1024 字节块写原子、完成写按序保留。QEMU 使用 raw + cache=directsync，减少宿主缓存对完成语义的干扰。此处终止的是停住的虚拟机，不能等同真实设备断电；不覆盖撕裂写、掉电缓存丢失、重排、多核或恢复过程中再次崩溃。

## 用例与判据

crashcase 先创建 clfile，再写入短固定内容；这是两个独立事务。恢复后允许文件不存在、空文件或完整内容，禁止部分内容。无崩溃控制组必须读到完整内容。该宽松内容判据不独立证明提交点的持久性，也不检查所有已有文件的内容。

恢复后另用只读 check_image.py 检查磁盘结构：区域边界、日志已清空、inode 类型和链接、块地址范围、重复块、位图分配一致性、目录悬空项、普通文件链接数及 inode 可达性。它面向当前 xv6 固定格式，不是通用 fsck；目录父子关系和目录链接数尚未完整校验。

原生算法只加测试钩子；early-clear 缺陷版本在已写提交头、尚未安装 home blocks 前提前清空日志头。正常运行仍完成安装，但在这个窗口停止会丢失恢复信息，结构检查应能检出部分安装或位图泄漏。缺陷仅在 workload 启用后生效；重启恢复不启用，避免把恢复代码缺陷混入本实验。

## 写入路径

用户 write → sys_write/sysfile.c → filewrite/file.c（大写可分事务）→ writei/fs.c → log_write/log.c（缓存记录及 pin）。end_op 在没有其他活动操作时提交：write_log → write_head（提交点）→ install_trans → 清空 write_head。bwrite/bio.c 通过 virtio_disk_rw 提交块写，完成中断确认；开机 initlog → recover_from_log 读取已提交日志并重放，再清空头。创建和数据写各有自己的事务，不能把整个 workload 当作单次原子操作。

本机可执行的宿主测试：`python -m unittest discover -s scripts -p test_stage2.py -v`。这些测试验证检查器对合成损坏的识别及源码补丁锚点，不替代 RISC-V 编译和 QEMU 实验。
