"""定时任务基础能力：定义、到期判定、执行、状态与 Windows 计划任务注册。

业务场景由各项目自己定义（备份什么、拉什么、多久一次），本包只负责"按节奏可靠地跑一次并留下痕迹"。
"""

from infra.schedule.models import Job, parse_interval
from infra.schedule.runner import is_due, run_job
from infra.schedule.store import list_jobs, load_job, read_state, save_job

__all__ = [
    "Job",
    "is_due",
    "list_jobs",
    "load_job",
    "parse_interval",
    "read_state",
    "run_job",
    "save_job",
]
