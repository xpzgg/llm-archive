---
name: qspinlock-mcs
description: 从 Linux vmcore 或 crash 输出分析 qspinlock 争用。用于重建 MCS 等待队列、确认哪些 CPU 在等同一把锁，或从 queued_spin_lock_slowpath 追查持锁者。
---

# 从等锁 CPU 反查谁还在持锁

FPGA 硅前现场先用 `platform-trace-handoff` 核查环境和日志，已有同批次检查结果时直接复用。

1. **确认锁对象，先找直接证据。** 核对 dump 与符号，用自旋栈、寄存器和对应指令确认锁地址。同一加锁点可能操作不同实例。读 locked、pending 和 tail。若只查持锁者，优先用调试内核中外层 raw_spinlock 的 owner、owner_cpu 和临界区栈交叉验证，证据充分即可结束。

2. **找出这把锁的等待者。** tail 非零时，按目标内核 `CONFIG_NR_CPUS` 和 `qspinlock_types.h` 解出队尾 CPU 和 idx。遍历各 CPU 的 per-CPU `qnodes`，按实际布局记录每个 `qnodes[idx].mcs` 的地址与 next。从队尾反查“谁的 next 指向我”，逐个找到前驱。另从栈和锁地址识别队列外的 pending 等待者。

3. **确认回溯到哪里。** 用 `qnodes[0].mcs.count`、栈和锁地址核实前驱仍在本次排队。队首通常在等锁字，其余节点在等前驱交接。内核先更新 tail 再接上 next，遇到断链或多个前驱时，结合执行位置区分入队中、交接中和残留指针，保留可验证片段。

4. **缩小持锁者范围。** locked 显示锁被持有时，用 `bt -a` 优先查其余 CPU。若中断里等锁，也查该 CPU 被打断的上下文。用同一对象的加锁、解锁位置验证候选。若持锁者又在等另一把锁，沿新锁地址继续追查。

先给持锁候选及依据，再列队首到队尾的 CPU、idx 和关键指针。仅有排除法线索时，说明还需哪处栈帧或锁地址才能确认。
