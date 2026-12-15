# QCC · 用 Agent 提升 RCU 与锁问题定位效率

[汇报流程图（可编辑 PPT）](flows/QCC-F1-F2-F6.pptx)

| 对策 | Skill | 配套材料 |
|---|---|---|
| F1 | [锁等待队列重建](skills/qspinlock-mcs/SKILL.md) | [流程图](flows/F1.png) · [MCS 重建原始资料](references/qspinlock_mcs_walk.md) |
| F2 | [RCU 停滞诊断](skills/rcu-stall/SKILL.md) | [流程图](flows/F2.png) · [分析脚本](skills/rcu-stall/scripts/parse_rcu_gp.py) · [Trace 样例](samples/) |
| F4 | [FPGA 硅前验证环境预检查](skills/platform-trace-handoff/SKILL.md) | |
| F6 | [定向复现](skills/rcu-lock-repro/SKILL.md) | [流程图](flows/F6.png) · [RCU](skills/rcu-lock-repro/references/rcu.md) · [锁调试](skills/rcu-lock-repro/references/lock.md) |
