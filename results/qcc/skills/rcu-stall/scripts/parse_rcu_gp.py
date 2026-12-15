#!/usr/bin/env python3
"""从一次启动的文本 ftrace 还原 Tree RCU GP 时间线。时间戳单位为秒。"""
import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field

EVENT = re.compile(
    r'\[(\d+)\]\s+(?:\S+\s+)?(\d+\.\d+):\s+(?:rcu:)?'
    r'(rcu_grace_period(?:_init)?|rcu_quiescent_state_report):\s+'
    r'(rcu_sched|rcu_preempt)\s+(-?\d+)\s+(.+)'
)


@dataclass
class GP:
    start: float = None
    end: float = None
    cpuqs: dict = field(default_factory=dict)
    # (timestamp, level, lo, hi, mask cleared or None for init, remaining, tasks)
    nodes: list = field(default_factory=list)

    @property
    def duration(self):
        if self.start is not None and self.end is not None:
            return (self.end - self.start) * 1000


def parse(stream):
    gps = defaultdict(GP)
    depths = defaultdict(int)
    bad = lost = 0
    for line in stream:
        if 'LOST' in line and 'EVENTS' in line:
            lost += 1
        match = EVENT.search(line)
        if not match:
            if 'rcu_grace_period' in line or 'rcu_quiescent_state_report:' in line:
                bad += 1
            continue
        cpu, stamp, event, flavor, number, payload = match.groups()
        key = flavor, int(number)
        t = float(stamp)
        parts = payload.split()
        try:
            if event == 'rcu_grace_period':
                action = parts[0]
                if action in ('start', 'end'):
                    if getattr(gps[key], action) is not None:
                        sys.exit(f'{key} 重复 {action}，请按启动或采集批次拆分输入')
                    setattr(gps[key], action, t)
                elif action == 'cpuqs':
                    gps[key].cpuqs.setdefault(int(cpu), t)
                continue
            if event == 'rcu_grace_period_init':
                level, lo, hi = map(int, parts[:3])
                mask = int(parts[3], 16)
                cleared = tasks = None
            else:
                cleared, mask = (int(x, 16) for x in parts[0].split('>'))
                level, lo, hi = map(int, parts[1:4])
                tasks = int(parts[4]) if len(parts) > 4 else None
            if min(level, lo, mask) < 0 or hi < lo:
                raise ValueError
        except (IndexError, ValueError):
            bad += 1
            continue
        depths[flavor] = max(depths[flavor], level)
        gps[key].nodes.append((t, level, lo, hi, cleared, mask, tasks))
    if bad or lost:
        print(f'注意：未解析行 {bad}，丢事件标记 {lost}，请核查采集完整性', file=sys.stderr)
    return gps, depths


def cpus(lo, hi, mask):
    return {lo + i for i in range(min(64, hi - lo + 1)) if mask & (1 << i)}


def ranges(values):
    groups = []
    for cpu in sorted(values):
        if groups and cpu == groups[-1][1] + 1:
            groups[-1][1] = cpu
        else:
            groups.append([cpu, cpu])
    return ','.join(str(a) if a == b else f'{a}-{b}' for a, b in groups) or '-'


def show(key, gp, depth, details):
    flavor, number = key
    def within(t):
        return (gp.start is None or t >= gp.start) and (gp.end is None or t <= gp.end)

    def stamp(t):
        return '-' if t is None else f'{t:.6f}'

    def when(t):
        if t is None or gp.start is None:
            return stamp(t)
        return f'{(t - gp.start) * 1000:+.3f}ms'

    cpuqs = {cpu: t for cpu, t in gp.cpuqs.items() if within(t)}
    initial, reports, latest, readers = set(), {}, {}, {}
    root_zero = None
    init_seen = uncertain = False
    for t, level, lo, hi, cleared, mask, tasks in sorted(gp.nodes, key=lambda n: n[0]):
        if not within(t):
            continue
        if level == 0 and mask == 0 and root_zero is None:
            root_zero = t
        if tasks is not None:
            readers[level, lo, hi] = tasks
        # 同一启动中树深固定。上层位对应子节点，只有叶级才展开为 CPU。
        if level != depth:
            continue
        if hi - lo >= 64:
            uncertain = True
            continue
        latest[lo, hi] = cpus(lo, hi, mask)
        if cleared is None:
            init_seen = True
            initial.update(latest[lo, hi])
        else:
            for cpu in cpus(lo, hi, cleared):
                reports.setdefault(cpu, t)

    duration = gp.duration
    state = (f'{duration:.3f}ms' if duration is not None else
             '缺 start/end' if gp.start is None and gp.end is None else
             '缺 end' if gp.end is None else '缺 start')
    print(f'{flavor} g={number} {state} start={stamp(gp.start)} end={stamp(gp.end)}')
    pending = set().union(*latest.values())
    last = max(reports.values(), default=None)
    slow = ranges(c for c, t in reports.items() if t == last)
    tail = ''
    if root_zero is not None and gp.end is not None:
        tail = f' 清零至结束={(gp.end - root_zero) * 1000:.3f}ms'
    print(f'  初始CPU={ranges(initial) if init_seen else "?"} '
          f'最后叶级上报={when(last)} CPU={slow} 根清零={when(root_zero)}{tail}')
    if pending:
        print(f'  最后观测的叶级掩码仍含 CPU={ranges(pending)}（需核对后续事件）')
    if any(readers.values()):
        print('  最后观测到 gp_tasks=1 的节点范围：',
              ', '.join(f'L{level}[{lo}-{hi}]' for (level, lo, hi), v in readers.items() if v))
    if uncertain or not init_seen or (duration is not None and initial - reports.keys()):
        print('  节点信息不全，CPU 集合或上报时间可能缺失')
    if details:
        print('  CPU      cpuqs       leaf_report   （相对 start，缺 start 时为秒）')
        for cpu in sorted(initial | reports.keys() | cpuqs.keys() | pending):
            print(f'  {cpu:3}  {when(cpuqs.get(cpu)):>12}  {when(reports.get(cpu)):>12}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', nargs='?', default='-', help='文本 trace，默认 stdin')
    parser.add_argument('--gp', type=int, help='按原始 g 值查看单个 GP 及逐 CPU 明细')
    parser.add_argument('--details', action='store_true', help='展开逐 CPU 明细')
    parser.add_argument('--top', type=int, default=0, help='最长的 N 个完整 GP，另列缺边界的 GP')
    parser.add_argument('--slow', type=float, default=0, help='完整 GP 最短耗时（ms）')
    parser.add_argument('--sort', choices=['seq', 'dur'], default='seq')
    args = parser.parse_args()
    if args.top < 0 or args.slow < 0:
        parser.error('筛选值应为非负数')
    if args.file == '-':
        gps, depths = parse(sys.stdin)
    else:
        with open(args.file, encoding='utf-8', errors='replace') as stream:
            gps, depths = parse(stream)
    partial, complete = [], []
    for key, gp in sorted(gps.items()):
        if args.gp is not None and key[1] != args.gp:
            continue
        if gp.duration is None:
            if gp.nodes or gp.start is not None or gp.end is not None or args.gp is not None:
                partial.append(key)
        elif gp.duration < 0:
            sys.exit(f'{key} end 早于 start，请核对时钟')
        elif gp.duration >= args.slow or args.gp is not None:
            complete.append(key)
    if not gps or (args.gp is not None and not (partial or complete)):
        sys.exit('未找到匹配的 GP，请核对原始 g 值、Trace 事件和格式')
    if args.top or args.sort == 'dur':
        complete.sort(key=lambda k: gps[k].duration, reverse=True)
    if partial:
        print('边界不全，需核对采集窗口与丢事件：')
    for key in partial + complete[:args.top or None]:
        show(key, gps[key], depths[key[0]], args.details or args.gp is not None)
    print(f'完整 GP（符合筛选）={len(complete)}，边界不全={len(partial)}')


if __name__ == '__main__':
    main()
