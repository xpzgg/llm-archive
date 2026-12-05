# native-eager Prefill 测试记录

## 测试信息

- 测试类型：native-eager 单请求 Prefill 功能测试，附初步性能数据。
- 时间标识：`20261205_090400`（来自结果目录；服务器时区未提供）。
- 结果目录：`bench_results/native-eager_prefill_20261205_090400_1273534/`。
- 汇总文件：上述目录下的 `summary.csv`。
- 请求模式：C1（最大请求并发 1），每个输入长度 5 个请求，每请求输出 1 token，round=1。
- 本轮没有独立热身和重复轮次；原始输出见文末。

此前用户提供的配置背景为单 Atlas A3、16 dies，GLM-5.2 W8A8，TP8 × PCP2、DCP1、EP 开启，`max-num-seqs=1`、`max-num-batched-tokens=1024`，模型路径 `/mnt/hulk_sfs/models/GLM-5.2-w8a8`。本次结果标记为 native-eager，但本条未附新的服务启动日志、实际版本或 Git SHA，以上配置背景未由本次日志重新核实；不以本地仓库 HEAD 代替服务器版本证据。

## 九个输入长度汇总

九点均为 PASS，表示脚本的请求完成、失败数、实际输入/输出长度及命令退出码校验通过。Mean TTFT 按原始汇总精度记录，输入长度按数值排序。

| 输入 tokens | 状态 | Mean TTFT（ms） |
| ---: | :---: | ---: |
| 1023 | PASS | 2072.7723740041256 |
| 1024 | PASS | 330.9644219465554 |
| 1025 | PASS | 1971.6937680728734 |
| 2048 | PASS | 711.7774319835007 |
| 3072 | PASS | 1114.8829001002014 |
| 3073 | PASS | 1406.0021799989045 |
| 4096 | PASS | 1476.7693581059575 |
| 8192 | PASS | 2998.2770377770066 |
| 16384 | PASS | 6184.274181909859 |

九点汇总仅提供 Mean TTFT；除下述 16384 点外，未提供 Median/P90。原始输出没有 P99，不补填或推算。

## 16384 点完整指标

| 指标 | 控制台值 |
| --- | ---: |
| Successful requests | 5 |
| Failed requests | 0 |
| Maximum request concurrency | 1 |
| Benchmark duration（s） | 30.93 |
| Total input tokens | 81920 |
| Total generated tokens | 5 |
| Request throughput（req/s） | 0.16 |
| Output token throughput（tok/s） | 0.16 |
| Peak output token throughput（tok/s） | 1.00 |
| Peak concurrent requests | 2.00 |
| Total token throughput（tok/s） | 2649.12 |

| 延迟指标（ms） | Mean | Median | P50 | P90 |
| --- | ---: | ---: | ---: | ---: |
| TTFT | 6184.27 | 6177.56 | 6177.56 | 6204.48 |
| TPOT（不含首 token） | 0.00 | 0.00 | 0.00 | 0.00 |
| ITL | 0.00 | 0.00 | 0.00 | 0.00 |
| E2EL | 6184.27 | 6177.56 | 6177.56 | 6204.48 |

以上保留控制台显示值。每请求仅输出 1 token，TPOT/ITL 实际不适用，汇总中 TPOT 为 `N/A`；控制台的 `0.00` 不代表 Decode 延迟为零。16384 点汇总的未舍入 Mean TTFT 为 `6184.274181909859 ms`。

## 结论与边界

本轮九个长度的单请求端到端 Prefill 功能检查通过。当前结果是每点 5 请求、单轮、无独立热身的初步计时数据，不能据此宣称性能达标或稳定的尾延迟水平，也不能仅凭 PASS 证明所有内部 PCP 分支已覆盖。精度暂不评估；1023/1025 点较高 TTFT 的原因未由本次输出确定。

## 原始控制台输出

以下按用户提供内容原样保存（含原汇总行顺序）。

```text
100%|██████████| 5/5 [00:30<00:00, 6.19s/it]
tip: install termplotlib and gnuplot to plot the metrics
============ Serving Benchmark Result ============
Successful requests:                     5
Failed requests:                         0
Maximum request concurrency:             1
Benchmark duration (s):                  30.93
Total input tokens:                      81920
Total generated tokens:                  5
Request throughput (req/s):              0.16
Output token throughput (tok/s):         0.16
Peak output token throughput (tok/s):    1.00
Peak concurrent requests:                2.00
Total token throughput (tok/s):          2649.12
---------------Time to First Token----------------
Mean TTFT (ms):                          6184.27
Median TTFT (ms):                        6177.56
P50 TTFT (ms):                           6177.56
P90 TTFT (ms):                           6204.48
-----Time per Output Token (excl. 1st token)------
Mean TPOT (ms):                          0.00
Median TPOT (ms):                        0.00
P50 TPOT (ms):                           0.00
P90 TPOT (ms):                           0.00
---------------Inter-token Latency----------------
Mean ITL (ms):                           0.00
Median ITL (ms):                         0.00
P50 ITL (ms):                            0.00
P90 ITL (ms):                            0.00
----------------End-to-end Latency----------------
Mean E2EL (ms):                          6184.27
Median E2EL (ms):                        6177.56
P50 E2EL (ms):                           6177.56
P90 E2EL (ms):                           6204.48
==================================================
PASS round=1 in=1023 out=1 TTFT=2072.7723740041256ms TPOT=N/Ams
PASS round=1 in=1024 out=1 TTFT=330.9644219465554ms TPOT=N/Ams
PASS round=1 in=1025 out=1 TTFT=1971.6937680728734ms TPOT=N/Ams
PASS round=1 in=16384 out=1 TTFT=6184.274181909859ms TPOT=N/Ams
PASS round=1 in=2048 out=1 TTFT=711.7774319835007ms TPOT=N/Ams
PASS round=1 in=3072 out=1 TTFT=1114.8829001002014ms TPOT=N/Ams
PASS round=1 in=3073 out=1 TTFT=1406.0021799989045ms TPOT=N/Ams
PASS round=1 in=4096 out=1 TTFT=1476.7693581059575ms TPOT=N/Ams
PASS round=1 in=8192 out=1 TTFT=2998.2770377770066ms TPOT=N/Ams
Results: bench_results/native-eager_prefill_20261205_090400_1273534/summary.csv
```
