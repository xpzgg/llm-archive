# GLM-5.2 xlite PCP 测试

单 Atlas A3 16 dies，TP8 × PCP2、DCP1、EP，GLM-5.2 W8A8。当前仅验证功能和性能，精度暂缓。

代码基线（两仓均为 `dsacp_pcp` 分支）：

- GVirt/xlite：`cf00a58686649c5f47d22fd17f50a549e656f512`
- vllm-ascend：`c40d7ed3c923cdc03e51d7b5d4256ae6a39bae1a`

在本目录启动服务：

```bash
cd dsacp
bash scripts/start_single_xlite.sh xlite
```

另一终端进入同一目录，等待服务就绪后运行：

```bash
bash scripts/bench_single.sh
```

后续功能、性能对照、参数和取证步骤见 [操作说明](scripts/README_pcp_testing.md)。先完成 smoke，再执行 prefill、boundary、decode；性能测试需显式运行。

脚本已通过 Bash 语法、Ruff 与 10 项主机模拟检查，真实 NPU 功能与性能待服务器测试。`server.json`、`bench_results/` 和 profile 等运行产物保留在本地。
