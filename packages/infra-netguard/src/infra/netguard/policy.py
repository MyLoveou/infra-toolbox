"""策略解析：把显式选择的来源快照与内联例外组合成 RuleSet。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from infra.netguard.errors import PolicyError
from infra.netguard.model import CidrSet, RuleDiff, RuleSet, SourceSnapshot

if TYPE_CHECKING:
    from infra.netguard.config import GuardConfig, PolicyConfig


def resolve_policy(policy: PolicyConfig, snapshots: Mapping[str, SourceSnapshot]) -> RuleSet:
    """合并策略声明的来源与 allow；缺快照或空快照直接报错。"""
    block: CidrSet = CidrSet()
    used: list[str] = []
    for source_name in policy.block_sources:
        snapshot = snapshots.get(source_name)
        if snapshot is None:
            raise PolicyError(f"缺少来源快照：{source_name}，先运行 fetch")
        if not snapshot.networks:
            raise PolicyError(f"来源快照为空：{source_name}")
        block = block.union(snapshot.cidr_set)
        used.append(source_name)
    try:
        return RuleSet.from_cidrs(block=block, allow=policy.allow, sources=used)
    except ValueError as exc:
        raise PolicyError(f"策略 {policy.name} 含无效 CIDR：{exc}") from exc


def guard_violation(diff: RuleDiff, guard: GuardConfig) -> str | None:
    """已有应用记录时判断新增/移除网段数是否超过阈值。"""
    problems: list[str] = []
    if len(diff.added) > guard.max_added:
        problems.append(f"新增 {len(diff.added)} 个网段，超过上限 {guard.max_added}")
    if len(diff.removed) > guard.max_removed:
        problems.append(f"移除 {len(diff.removed)} 个网段，超过上限 {guard.max_removed}")
    return "；".join(problems) if problems else None
