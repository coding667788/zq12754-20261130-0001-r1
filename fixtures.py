"""castpermit 内存 fixture：合成园区通知场景。

所有夹具遵守题面上限：≤7 区、≤24 事件、≤8 申请；不构造放大压测数据。
"""

from copy import deepcopy

# 通知类别：news 可下传（父区可授予），alert 不可下传（父区授予对下游无效）。
CATEGORIES = {
    "news": {"delegable": True},
    "alert": {"delegable": False},
}


def main_scenario():
    """主场景：5 区、9 事件、8 申请，快照版本 1。

    区域树：
        hq
        ├── north
        │   └── north-lab
        └── south
            └── south-pier
    """
    zones = [
        {"id": "hq", "parent": None},
        {"id": "north", "parent": "hq"},
        {"id": "north-lab", "parent": "north"},
        {"id": "south", "parent": "hq"},
        {"id": "south-pier", "parent": "south"},
    ]
    events = [
        # 全园 news 通用许可（批次 B1）
        {"type": "issue", "slot": 0, "recorded": 1, "auth_id": "rec-park-news",
         "batch": "B1", "member": "*", "category": "news", "zone": "hq",
         "effect": "allow", "valid_until": None},
        # 孙区 north-lab 拒绝 news（批次 B1）——父区许可与孙区拒绝
        {"type": "issue", "slot": 0, "recorded": 1, "auth_id": "rec-lab-deny",
         "batch": "B1", "member": "*", "category": "news", "zone": "north-lab",
         "effect": "deny", "valid_until": None},
        # south 泛拒绝（批次 B2）
        {"type": "issue", "slot": 1, "recorded": 1, "auth_id": "rec-south-deny",
         "batch": "B2", "member": "*", "category": "*", "zone": "south",
         "effect": "deny", "valid_until": None},
        # south 同区更具体例外：amy/news，时隙 4 末自然过期（批次 B2）
        {"type": "issue", "slot": 1, "recorded": 1, "auth_id": "rec-amy-south",
         "batch": "B2", "member": "amy", "category": "news", "zone": "south",
         "effect": "allow", "valid_until": 4},
        # hq 明确的不可委托拒绝 alert（批次 B3）——祖先 final 拒绝优先
        {"type": "issue", "slot": 2, "recorded": 1, "auth_id": "rec-alert-final",
         "batch": "B3", "member": "*", "category": "alert", "zone": "hq",
         "effect": "deny", "final": True, "valid_until": None},
        # south 试图为 amy/alert 设同区例外（应被祖先 final 拒绝压制）
        {"type": "issue", "slot": 2, "recorded": 1, "auth_id": "rec-amy-alert",
         "batch": "B3", "member": "amy", "category": "alert", "zone": "south",
         "effect": "allow", "valid_until": None},
        # 同一时隙两个续发批次：bob/news @north，批次 B4 与 B5
        {"type": "issue", "slot": 3, "recorded": 1, "auth_id": "rec-bob-1",
         "batch": "B4", "member": "bob", "category": "news", "zone": "north",
         "effect": "allow", "valid_until": None},
        {"type": "issue", "slot": 3, "recorded": 1, "auth_id": "rec-bob-2",
         "batch": "B5", "member": "bob", "category": "news", "zone": "north",
         "effect": "allow", "valid_until": None},
        # 撤权只撤指定签发批次 B4（B5 不受影响）
        {"type": "revoke", "slot": 6, "recorded": 1, "batch": "B4"},
    ]
    applications = [
        {"app_id": "a1", "member": "amy", "category": "news",
         "zone": "north-lab", "slot": 1},
        {"app_id": "a2", "member": "amy", "category": "news",
         "zone": "south", "slot": 2},
        {"app_id": "a3", "member": "amy", "category": "news",
         "zone": "south", "slot": 3},
        {"app_id": "a4", "member": "amy", "category": "news",
         "zone": "south", "slot": 4},
        {"app_id": "a5", "member": "amy", "category": "news",
         "zone": "south", "slot": 5},
        {"app_id": "a6", "member": "amy", "category": "alert",
         "zone": "south", "slot": 3},
        {"app_id": "a7", "member": "bob", "category": "news",
         "zone": "north", "slot": 5},
        {"app_id": "a8", "member": "bob", "category": "news",
         "zone": "north", "slot": 6},
    ]
    return deepcopy({
        "zones": zones,
        "categories": CATEGORIES,
        "events": events,
        "applications": applications,
        "version": 1,
    })


def backfill_scenario():
    """补录场景：2 区、3 事件、3 申请。

    rec-cy-south 在版本 2 才录入（晚到补录，生效时隙为 1）：
    历史版本 1 的重放保持当时可见事件不变，仅新快照版本 2 可见。
    """
    zones = [
        {"id": "hq", "parent": None},
        {"id": "south", "parent": "hq"},
    ]
    events = [
        {"type": "issue", "slot": 0, "recorded": 1, "auth_id": "rec-park-news",
         "batch": "K1", "member": "*", "category": "news", "zone": "hq",
         "effect": "allow", "valid_until": None},
        {"type": "issue", "slot": 1, "recorded": 1, "auth_id": "rec-south-deny",
         "batch": "K1", "member": "*", "category": "*", "zone": "south",
         "effect": "deny", "valid_until": None},
        # 晚到补录：版本 2 才录入，但生效时隙为 1
        {"type": "issue", "slot": 1, "recorded": 2, "auth_id": "rec-cy-south",
         "batch": "K2", "member": "cy", "category": "news", "zone": "south",
         "effect": "allow", "valid_until": None},
    ]
    applications = [
        {"app_id": "p1", "member": "cy", "category": "news",
         "zone": "south", "slot": 2},
        {"app_id": "p2", "member": "dan", "category": "news",
         "zone": "south", "slot": 2},
        {"app_id": "p3", "member": "dan", "category": "alert",
         "zone": "hq", "slot": 2},
    ]
    return deepcopy({
        "zones": zones,
        "categories": CATEGORIES,
        "events": events,
        "applications": applications,
    })
