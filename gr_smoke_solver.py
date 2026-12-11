"""阶段 A 演示用的离线 solver（python 类型），不联网不花钱。

签名遵循 spec §5.x：``run(input: dict, ctx) -> str``。它把输入里声明的技能串成
一句回复，使规则检查（contains 各技能名）能通过——演示「跑完一次得到通过率」。

正式评测集就位后，本文件会被真实的 prompt solver + 网关调用取代，这里只是
让 ``pbench run`` 开箱可跑的占位。
"""

from __future__ import annotations

from typing import Any


def run(inp: dict[str, Any], ctx: Any) -> str:
    skills = inp.get("skills", [])
    title = inp.get("jd_title", "")
    return f"{title} 岗位常用技术栈：{'、'.join(str(s) for s in skills)}。"
