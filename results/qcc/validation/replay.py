"""复核两份 LKML 案例的关键字段。输入为对应报告的原始 HTML，限本次样例。"""
import html
import re
import sys
from pathlib import Path

def lock(log):
    cpu,task = re.search(r'BUG: spinlock recursion on CPU#(\d+), (\S+)',log).groups()
    addr,owner,ocpu = re.search(r'lock: (\w+), .*?\.owner: ([^,]+), .owner_cpu: (\d+)',log).groups()
    waiting = re.search(r'BUG: spinlock lockup on CPU#(\d+), ([^,]+), (\w+)',log).groups()
    frame = re.search(r'\(_raw_spin_lock_nested\+.*? from .*?\((\w+)\+',log)[1]
    print('lock address   ',addr)
    print('owner          ',owner,' CPU',ocpu)
    print('requester      ',task,' CPU',cpu)
    print('lockup         ',*waiting)
    print('caller         ',frame)
    print('same task / CPU / lock:', (cpu,task,addr)==waiting==(ocpu,owner,addr))

def stall(log):
    reporter,gp = re.search(r'detected by (\d+), .*? g=(\d+),',log).groups()
    mask = re.search(r'All QSes seen, .*?qsmask (0x\w+)',log)[1]
    delay,number = re.search(r"timer wakeup didn't happen for (\d+) jiffies! g(\d+)",log).groups()
    cpu = re.search(r'Possible timer handling issue on cpu=(\d+)',log)[1]
    starved,seq,core = re.search(r'kthread starved for (\d+) jiffies! g(\d+).*?->cpu=(\d+)',log).groups()
    if not (gp==number==seq and cpu==core):
        raise ValueError("告警字段不属于同一个 GP 或 CPU")
    print('GP',gp,'  reported by CPU',reporter)
    print('All QSes seen   root qsmask',mask)
    print('timer wakeup overdue  ',delay,'jiffies')
    print('GP thread starved     ',starved,'jiffies')
    print('timer suspect         CPU',cpu)
    print('GP thread             CPU',core)

if __name__=='__main__':
    data=Path(sys.argv[2]).read_text(errors='replace')
    log=html.unescape(re.sub('<[^>]+>', '',data))
    {'F1':lock,'F2':stall}[sys.argv[1]](log)
