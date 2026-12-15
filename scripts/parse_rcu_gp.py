#!/usr/bin/env python3
"""兼容旧命令路径，分析逻辑随 rcu-stall Skill 维护。"""
from pathlib import Path
from runpy import run_path

if __name__ == "__main__":
    skill = Path(__file__).resolve().parents[1] / "results/qcc/skills/rcu-stall"
    run_path(str(skill / "scripts/parse_rcu_gp.py"), run_name="__main__")
