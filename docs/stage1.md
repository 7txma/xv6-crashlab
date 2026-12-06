# 第一阶段与下一步

## 验收范围

保留项目原始历史，官方 xv6 通过 subtree 接入；提交号见 UPSTREAM_COMMIT。
安装 RISC-V GCC、Binutils、QEMU、GDB，未改动上游内核。
完整测试实际结果见本地 results/*.json 及对应日志。
默认单核、128 MiB，不能推广为多核或断电可靠性结论。

## 下一步（尚未实现）

沿 sysfile.c -> file.c -> fs.c -> log.c -> bio.c -> virtio_disk.c 跟踪小文件写入。
理解 write_log -> write_head -> install_trans -> write_head，以及 recover_from_log。
注意大 write 可分多个事务，需区分系统调用返回与持久化承诺。

第二阶段先做单核、串行短操作，从固定镜像开始。
明确模型为块写原子、完成写按序保留；暂不包含撕裂写、乱序。
在指定写完成点停止，保留镜像并重启；记录用例、注入点、恢复及检查结果。
原生版本和植入缺陷版本分别报告，不依赖必须发现原生 Bug。
普通 panic 或定时 kill 不等于物理断电，需明确宿主缓存与虚拟磁盘语义。
恢复前不能重建故障镜像；baseline 的临时磁盘清理方式不适用于崩溃重放。

## 本机实际验收
完整 usertests 已通过（包含慢速测试），结果为 ALL TESTS PASSED。原始日志和版本摘要已归档至 docs/validation/。官方源码树校验一致，未改内核。
