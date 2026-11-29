"""castpermit —— 合成园区通知成员记录校验（裁决回放）。

仅使用 Python 3.12 标准库，全部在内存中同步处理。
字段与裁决规则的完整说明见 RULES.md。
"""

from __future__ import annotations

import json

WILDCARD = "*"

# 同一时隙内的事件处理相位：先过期与撤权，再签发，最后处理申请（申请不在事件中）。
_EVENT_PHASE = {"expire": 0, "revoke": 0, "issue": 1}

# 题面上限
MAX_ZONES = 7
MAX_EVENTS = 24
MAX_APPLICATIONS = 8


# ---------------------------------------------------------------- 结构准备

def _zone_paths(zone_list):
    """返回 {zone_id: [根, ..., 自身]} 的祖先路径表，并校验单根无环。"""
    parent = {}
    for z in zone_list:
        zid = z["id"]
        if zid in parent:
            raise ValueError(f"duplicate zone id: {zid}")
        parent[zid] = z.get("parent")
    if not any(p is None for p in parent.values()):
        raise ValueError("zone tree has no root")
    paths = {}
    for zid in parent:
        chain = []
        cur = zid
        while cur is not None:
            if cur in chain:
                raise ValueError("zone tree has a cycle")
            if cur not in parent:
                raise ValueError(f"unknown parent zone: {cur}")
            chain.append(cur)
            cur = parent[cur]
        chain.reverse()
        paths[zid] = chain
    return paths


def _prepare_events(events):
    """附加稳定序号并按 (slot, 相位, 序号) 排序，保证同时隙先撤权后签发。"""
    prepared = []
    for seq, e in enumerate(events):
        if e["type"] not in _EVENT_PHASE:
            raise ValueError(f"unknown event type: {e['type']}")
        p = dict(e)
        p["_seq"] = seq
        prepared.append(p)
    prepared.sort(key=lambda e: (e["slot"], _EVENT_PHASE[e["type"]], e["_seq"]))
    return prepared


def _active_records(prepared_events, version, slot):
    """重放到 (version, slot)：可见事件按序应用，返回该时隙有效的授权记录。

    - 快照版本：仅 recorded <= version 的事件可见（晚到补录不影响历史版本）。
    - revoke 只撤指定批次中已存在的签发记录（同时隙后续签发的同批记录不受影响）。
    - expire 事件提前作废指定记录；valid_until 为含端点的自然过期。
    """
    records = {}
    order = []
    for e in prepared_events:
        if e["recorded"] > version or e["slot"] > slot:
            continue
        etype = e["type"]
        if etype == "issue":
            rec = {
                "auth_id": e["auth_id"],
                "batch": e["batch"],
                "member": e["member"],
                "category": e["category"],
                "zone": e["zone"],
                "effect": e["effect"],
                "final": bool(e.get("final", False)),
                "valid_until": e.get("valid_until"),
                "revoked": False,
                "expired": False,
            }
            records[rec["auth_id"]] = rec
            order.append(rec["auth_id"])
        elif etype == "revoke":
            for r in records.values():
                if r["batch"] == e["batch"]:
                    r["revoked"] = True
        else:  # expire
            if e["auth_id"] in records:
                records[e["auth_id"]]["expired"] = True
    active = []
    for aid in order:
        r = records[aid]
        if r["revoked"] or r["expired"]:
            continue
        if r["valid_until"] is not None and r["valid_until"] < slot:
            continue
        active.append(r)
    return active


# ---------------------------------------------------------------- 匹配工具

def _matches(record, member, category):
    return (
        record["member"] in (WILDCARD, member)
        and record["category"] in (WILDCARD, category)
    )


def _strictly_more_specific(allow, deny):
    """allow 的匹配域是 deny 的真子集（逐字段不更宽，且至少一个字段更具体）。"""
    more = False
    for field in ("member", "category"):
        if deny[field] != WILDCARD and allow[field] != deny[field]:
            return False
        if deny[field] == WILDCARD and allow[field] != WILDCARD:
            more = True
    return more


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------- 裁决

def _decision(app, decision, rule, rec, zone_path):
    return {
        "app_id": app["app_id"],
        "member": app["member"],
        "category": app["category"],
        "zone": app["zone"],
        "slot": app["slot"],
        "decision": decision,
        # 使用的批准批次：仅允许时取决定许可的批次，拒绝为 None
        "batch": rec["batch"] if (rec is not None and decision == "allow") else None,
        "evidence": {
            "rule": rule,
            "auth_id": rec["auth_id"] if rec is not None else None,
            "batch": rec["batch"] if rec is not None else None,
            "zone_path": list(zone_path),
        },
    }


def _evaluate(paths, categories, prepared_events, app, version):
    zone = app["zone"]
    if zone not in paths:
        raise ValueError(f"unknown zone: {zone}")
    if app["category"] not in categories:
        raise ValueError(f"unknown category: {app['category']}")
    slot = app["slot"]
    path = paths[zone]                      # 根 .. 本区
    on_path = set(path)
    depth = {z: i for i, z in enumerate(path)}
    delegable = bool(categories[app["category"]].get("delegable", False))

    active = _active_records(prepared_events, version, slot)
    matching = [
        r for r in active
        if r["zone"] in on_path and _matches(r, app["member"], app["category"])
    ]

    def zone_path(rec):
        return path[path.index(rec["zone"]):]

    # 证据选择：离申请区最近（最深）者优先，并列取 auth_id 最小者。
    def pick(candidates):
        return min(candidates, key=lambda r: (-depth[r["zone"]], r["auth_id"]))

    # 规则 1：祖先路径上明确的不可委托拒绝（final deny）绝对优先。
    final_denies = [r for r in matching if r["effect"] == "deny" and r["final"]]
    if final_denies:
        rec = pick(final_denies)
        return _decision(app, "deny", "final-deny", rec, zone_path(rec))

    # 有效许可：本区许可，或祖先区且类别可下传的许可（父区只可授予可下传类别）。
    eff_allows = [
        r for r in matching
        if r["effect"] == "allow" and (r["zone"] == zone or delegable)
    ]

    # 规则 2：普通拒绝沿祖先路径继承；只有同区严格更具体的有效许可例外
    # 才能打破该同区泛拒绝；下层区域的许可不能打破上层拒绝。
    unbroken = []
    for d in matching:
        if d["effect"] != "deny" or d["final"]:
            continue
        broken = any(
            a["zone"] == d["zone"] and _strictly_more_specific(a, d)
            for a in eff_allows
        )
        if not broken:
            unbroken.append(d)
    if unbroken:
        rec = pick(unbroken)
        return _decision(app, "deny", "deny", rec, zone_path(rec))

    # 规则 3：存在有效许可则允许。
    if eff_allows:
        rec = pick(eff_allows)
        return _decision(app, "allow", "allow", rec, zone_path(rec))

    # 规则 4：无任何有效许可，默认拒绝。
    return _decision(app, "deny", "default-deny", None, [zone])


def evaluate_application(zones, categories, events, application, version):
    """对单个申请在指定快照版本下逐时隙重放并裁决（小参考入口）。"""
    paths = _zone_paths(zones)
    prepared = _prepare_events(events)
    return _evaluate(paths, categories, prepared, application, version)


# ---------------------------------------------------------------- 区间合并

def _merge_intervals(decisions):
    """同一成员/类别/区域、决策相同且证据完全相同的相邻时隙合并为区间。"""
    groups = {}
    for d in decisions:
        key = (d["member"], d["category"], d["zone"], d["decision"], _canon(d["evidence"]))
        groups.setdefault(key, []).append(d)
    intervals = []
    for (member, category, zone, decision, _ev), ds in groups.items():
        ds.sort(key=lambda d: (d["slot"], d["app_id"]))
        start = prev = ds[0]["slot"]
        app_ids = [ds[0]["app_id"]]
        sample = ds[0]
        for d in ds[1:]:
            if d["slot"] == prev + 1:
                prev = d["slot"]
                app_ids.append(d["app_id"])
                continue
            intervals.append(_interval(sample, member, category, zone, decision,
                                       start, prev, app_ids))
            start = prev = d["slot"]
            app_ids = [d["app_id"]]
            sample = d
        intervals.append(_interval(sample, member, category, zone, decision,
                                   start, prev, app_ids))
    intervals.sort(key=lambda iv: (
        iv["member"], iv["category"], iv["zone"], iv["start"], iv["decision"],
        _canon(iv["evidence"]),
    ))
    return intervals


def _interval(sample, member, category, zone, decision, start, end, app_ids):
    return {
        "member": member,
        "category": category,
        "zone": zone,
        "decision": decision,
        "batch": sample["batch"],
        "evidence": sample["evidence"],
        "start": start,
        "end": end,
        "slots": list(range(start, end + 1)),
        "app_ids": list(app_ids),
    }


# ---------------------------------------------------------------- 入口

def run(zones, categories, events, applications, version):
    """回放全部申请，返回 {"version", "decisions", "intervals"}。

    输出按规范键排序，与申请输入顺序无关（字节级一致见 canonical_json）。
    """
    if len(zones) > MAX_ZONES:
        raise ValueError(f"too many zones: {len(zones)} > {MAX_ZONES}")
    if len(events) > MAX_EVENTS:
        raise ValueError(f"too many events: {len(events)} > {MAX_EVENTS}")
    if len(applications) > MAX_APPLICATIONS:
        raise ValueError(
            f"too many applications: {len(applications)} > {MAX_APPLICATIONS}")
    paths = _zone_paths(zones)
    prepared = _prepare_events(events)
    decisions = [_evaluate(paths, categories, prepared, a, version)
                 for a in applications]
    decisions.sort(key=lambda d: (d["member"], d["category"], d["zone"],
                                  d["slot"], d["app_id"]))
    return {
        "version": version,
        "decisions": decisions,
        "intervals": _merge_intervals(decisions),
    }


def canonical_json(result):
    """结果的规范字节串：键排序、紧凑分隔，申请排序变化时逐字节一致。"""
    return json.dumps(result, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
