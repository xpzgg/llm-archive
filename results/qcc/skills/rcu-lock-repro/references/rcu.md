# RCU 复现时如何选事件

以下 `rcu_*` 事件属于 `rcu` 组。先查目标机实际支持情况，多数依赖 `CONFIG_RCU_TRACE`。按症状选一条路径。

## 普通 GP 慢或 stall

**先还原等待集合。** 在独立 tracefs 实例的目录下开启三项基础事件，覆盖异常前的 GP 起点到告警或结束。跨节点上报可能发生在其他 CPU，首轮保留全核 RCU 事件。

```sh
echo 1 > events/rcu/rcu_grace_period/enable
echo 1 > events/rcu/rcu_grace_period_init/enable
echo 1 > events/rcu/rcu_quiescent_state_report/enable
```

用 `rcu-stall` 自带的 `scripts/parse_rcu_gp.py` 对照 GP 起止、初始 qsmask、cpuqs、叶级上报及根清零。缺 end 时结合最后掩码、采集截止点和告警判断。若现场是 expedited GP，改查 `rcu_exp_grace_period`，按需加 `rcu_exp_funnel_lock`。

**根据最后一次进展缩小范围。**

- **同一 CPU 长期留在掩码里**。加 `rcu_fqs` 看扫描对目标 CPU 的处理，结合目标核多次栈和 `irq:irq_handler_entry`、`irq:irq_handler_exit`、`irq:softirq_entry`、`irq:softirq_exit` 看什么在持续运行。怀疑长时间关中断或禁抢占时，单独用 `irqsoff` 或 `preemptoff` tracer 找最长区间。栈稳定在自旋路径时转查同一把锁。
- **怀疑读者被抢占**。可抢占 RCU 下按 PID 关联 `rcu_preempt_task`、`sched:sched_switch`、`rcu_unlock_preempted_task`，确认阻塞目标 GP 的任务何时恢复并退出读侧。
- **出现 All QSes seen 或 GP 线程告警**。按 GP 线程 PID 追 `sched:sched_wakeup` 到 `sched:sched_switch` 的首次切入。已唤醒但迟迟未运行就查调度。唤醒本身晚且线程在等定时器时，按 timer 对象配对 `timer:timer_start` 和 `timer:timer_expire_entry`，再看回调到唤醒的间隔。

## 回调积压或执行延迟

**先分清等待 GP 和等待执行。** 用 `rcu_grace_period` 看 GP 周转，结合 `rcu_segcb_stats` 同一队列、同一采样阶段的连续记录，以及 `rcu_batch_start`、`rcu_batch_end` 的批次耗时和执行个数。

- WAIT 持续积压且 GP 推进慢，回到 GP 路径。DONE 已积压而批次稀少，按 RCU 向量配对 `irq:softirq_raise` 和 `irq:softirq_entry` 查看延迟。若启用回调卸载，加 `rcu_nocb_wake` 和对应回调线程的唤醒、切换记录。
- **要查某个回调**，短窗口开启 `rcu_callback`、`rcu_invoke_callback`，按 rhp、函数和先后次序配对注册与开始调用，注意对象复用。若怀疑函数本身慢，再用仅跟踪该函数的 function_graph 测入口到返回耗时。批次耗时包含同批其他回调和调度延迟。
- **怀疑同一 rcu_head 重复入队**，用 `CONFIG_DEBUG_OBJECTS_RCU_HEAD` 调试内核复测，保留第一条对象告警和调用栈。
