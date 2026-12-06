# 环境与复现

本机：Windows + WSL 2 Ubuntu 26.04.1 LTS，x86_64。
在 Ubuntu 中执行（不能直接使用 Windows Python）：

```bash
sudo apt-get update
sudo apt-get install -y git build-essential python3 bc gdb-multiarch gcc-riscv64-linux-gnu binutils-riscv64-linux-gnu
sudo apt-get install -y qemu-system-riscv
```

Ubuntu 24.04 的 QEMU 包按 MIT 说明使用 qemu-system-misc。
安装后检查 qemu-system-riscv64 --version，不能仅凭包安装成功判断。

```bash
git clone https://github.com/7txma/xv6-crashlab.git
cd xv6-crashlab
python3 scripts/baseline.py
```

本机已有仓库对应 WSL 路径：/mnt/e/操作系统竞赛/xv6-crashlab 。
脚本输出 ALL TESTS PASSED，JSON 中 status 为 PASS 即通过。
失败/超时返回非零退出码，慢机器可加 --timeout 1800。
脚本保存原始日志及 GCC/QEMU 版本。results 默认不提交。

xv6 是普通源码子目录，无需初始化 submodule。
基线固定后不要自动更新上游。各人在独立分支开发，集成后运行回归。
