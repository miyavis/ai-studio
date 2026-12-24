"""Validation records, formatting and enforcement."""
from __future__ import annotations

from .rules import ERROR, RULES, WARN
from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    rule: str
    target: str
    message: str
    level: str

    def __str__(self) -> str:
        basis = RULES.get(self.rule, ("", ""))[1]
        return f"[{self.level.upper()}] {self.rule} @ {self.target}：{self.message}（依据：{basis}）"


def rules_covered() -> tuple[str, ...]:
    return tuple(RULES)


def _add(findings: list[Finding], rule: str, target: str, message: str) -> None:
    findings.append(Finding(rule=rule, level=RULES[rule][0], target=target, message=message))


def findings_text(findings: list[Finding]) -> str:
    if not findings:
        return "  拦截检查通过：0 error / 0 warn"
    order = {ERROR: 0, WARN: 1}
    lines = []
    for item in sorted(findings, key=lambda f: (order[f.level], f.rule, f.target)):
        lines.append(f"  {item}")
    errors = sum(1 for f in findings if f.level == ERROR)
    warns = len(findings) - errors
    lines.insert(0, f"  共 {errors} 条 error / {warns} 条 warn")
    return "\n".join(lines)


def enforce(findings: list[Finding], *, mode: str = "error", source: str = "project.json") -> None:
    """error 阻断渲染，warn 只打印；mode=warn 全部降级，mode=off 全部静默。"""
    if mode == "off":
        return
    errors = [f for f in findings if f.level == ERROR]
    warns = [f for f in findings if f.level == WARN]
    for item in warns:
        print(f"  [警告] {source}: {item}")
    if not errors:
        return
    if mode == "warn":
        for item in errors:
            print(f"  [警告·降级] {source}: {item}")
        return
    detail = "；".join(f"{f.rule}@{f.target}" for f in errors[:12])
    more = "" if len(errors) <= 12 else f"（另有 {len(errors) - 12} 条）"
    raise ValueError(
        f"{source}: 进 GPU 前拦截未通过，共 {len(errors)} 条 error —— {detail}{more}。"
        "请修正提示词/参数后重跑校验，或把 config.json 的 lint.prompt_lint 改为 \"warn\" 临时放行。"
    )
