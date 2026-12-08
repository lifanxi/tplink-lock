"""Discover TP-LINK smart locks and decode read-only status and history."""

from datetime import datetime, timezone

from . import cloud as login


# SmartLockStatus.getLockStatusDesc() and the Android string resources, 5.16.5.2030.
STATUS_LABELS = {
    0: "正常",
    1: "门锁破坏",
    2: "已上锁",
    3: "门未关",
    4: "门虚掩",
    5: "已开锁",
    7: "门未锁好",
}
EVENT_LABELS = {
    1: {
        42: "门锁破坏", 43: "门锁锁定", 44: "门锁解除锁定",
        45: "开门成功", 46: "开门成功", 47: "开门成功", 48: "开门成功",
        51: "开门成功", 52: "开门成功", 53: "开门成功", 60: "开门成功",
        54: "室内开门", 55: "关门上锁", 56: "门虚掩", 57: "门未关",
        61: "逗留", 65: "门铃", 67: "门未锁好", 68: "门铃",
    },
    2: {
        26: "电池电量低", 28: "电池电量耗尽",
        30: "锂电池电量低", 31: "锂电池电量耗尽",
        32: "干电池电量低", 33: "干电池电量耗尽",
        42: "锂电池电量低", 43: "锂电池电量耗尽",
    },
}

# Message subtypes that describe a physical door or lock state.
# Other messages (such as a locked keypad) must not change the status sensor.
HISTORY_STATUS_CODES = {
    **{subtype: 5 for subtype in (45, 46, 47, 48, 51, 52, 53, 54, 60)},
    55: 2,
    56: 4,
    57: 3,
    67: 7,
}


def status_query(device_id):
    """Describe the call passed to TPNetworkContext, before HTTP authentication."""
    device_id = device_id.strip()
    if not device_id:
        raise ValueError("需要门锁的云端设备 ID")
    return {
        "service": "service.cloud",
        "path": "/biz/v1/getDeviceConfig",
        "params": {
            "deviceId": device_id,
            "moduleSectionInfo": {"dev_manager": {"name": "dev_status"}},
        },
    }


def optional_uint(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return None


def percent(value):
    number = optional_uint(value)
    return number if number is not None and number <= 100 else None


def decode_status(data):
    """Decode the successful JSON result consumed by the Android device list."""
    try:
        status = data["config"]["dev_manager"]["dev_status"]
    except (TypeError, KeyError) as exc:
        raise ValueError("需要含 config.dev_manager.dev_status 的成功响应") from exc
    if not isinstance(status, dict):
        raise ValueError("dev_status 应为 JSON 对象")
    code = optional_uint(status.get("lock_status"))
    return {
        "lock_status_code": code,
        "lock_status": STATUS_LABELS.get(code, "未知"),
        "power_level_percent": percent(status.get("power_level")),
        "power_level_li_percent": percent(status.get("power_level_li")),
        "config_version": data.get("configVersion"),
    }


def cloud_result(session, method, params):
    reply = login.request_cloud("/biz/v1/" + method, params, session["terminalUUID"], session["token"])
    if reply["error_code"]:
        raise login.CloudError(reply)
    result = reply.get("result")
    if not isinstance(result, dict):
        raise ValueError("云端成功响应缺少 result 对象")
    return result


def response_list(result, key):
    items = result.get(key)
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError(f"云端响应缺少有效的 {key} 列表")
    return items


def list_locks(session):
    groups = []
    last_group = ""
    seen_group_cursors = {""}
    seen_groups = set()
    while True:
        result = cloud_result(session, "getDeviceGroupList", {
            "lastGroupId": last_group, "pGroupId": "-1", "limit": 50, "level": 20,
        })
        page = response_list(result, "deviceGroupList")
        for group in page:
            group_id = group.get("groupId")
            if not isinstance(group_id, str) or not group_id:
                raise ValueError("家庭分组缺少 groupId")
            if group_id not in seen_groups:
                groups.append(group_id)
                seen_groups.add(group_id)
        if len(page) < 50:
            break
        cursor = page[-1]["groupId"]
        if cursor in seen_group_cursors:
            raise ValueError("家庭分组分页游标未前进")
        seen_group_cursors.add(cursor)
        last_group = cursor

    locks = {}
    for group_id in groups:
        last_index = 0
        seen_indices = {0}
        while True:
            query_value = {"groupId": "0", "pGroupId": group_id,
                           "relation": "owner|sharer|trustee|contact"}
            if last_index:
                query_value["lastIndex"] = last_index
            result = cloud_result(session, "getDeviceListByTag", {
                "queryTag": "group", "queryValue": query_value, "limit": 50, "multiRegion": 0,
            })
            page = response_list(result, "deviceList")
            for device in page:
                if device.get("deviceType") != "SMARTHOME.SMARTLOCK":
                    continue
                device_id = device.get("deviceId")
                if not isinstance(device_id, str) or not device_id:
                    raise ValueError("门锁设备缺少 deviceId")
                locks[device_id] = {
                    "device_id": device_id,
                    "name": device.get("alias") or device.get("deviceName") or device.get("deviceModel"),
                    "model": device.get("deviceModel"),
                    "online": device.get("online"),
                    "time_zone": device.get("timeZone"),
                }
            if len(page) < 50:
                break
            cursor = optional_uint(result.get("nextIndex"))
            if cursor is None or cursor in seen_indices:
                raise ValueError("设备列表分页游标未前进")
            seen_indices.add(cursor)
            last_index = cursor
    return list(locks.values())


def fetch_status(session, device):
    query = status_query(device["device_id"])
    queried_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = cloud_result(session, "getDeviceConfig", query["params"])
    status = decode_status(result)
    return {
        **device,
        **status,
        "dry_battery_percent": status["power_level_percent"],
        "lithium_battery_percent": status["power_level_li_percent"],
        "queried_at": queried_at,
    }


def utc_time(value, milliseconds=False):
    number = optional_uint(value)
    if not number:
        return None
    try:
        timestamp = number / 1000 if milliseconds else number
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(
            timespec="milliseconds" if milliseconds else "seconds")
    except (ValueError, OverflowError, OSError):
        return None


def decode_event(message):
    subtypes = message.get("msgSubType")
    if not isinstance(subtypes, list):
        raise ValueError("消息缺少 msgSubType 列表")
    message_type = optional_uint(message.get("msgType"))
    codes = [optional_uint(value) for value in subtypes]
    labels = [EVENT_LABELS.get(message_type, {}).get(code, "未知事件") for code in codes]
    return {
        "msg_id": message["msgId"],
        "index": message["index"],
        "msg_type": message_type,
        "msg_sub_types": codes,
        "event": "、".join(dict.fromkeys(labels)) or "未知事件",
        "time": message.get("time"),
        "occurred_at": utc_time(message.get("time")),
        "create_time": message.get("createTime"),
        "created_at": utc_time(message.get("createTime"), milliseconds=True),
        **{key: message[key] for key in ("content", "extend") if key in message},
    }


def status_from_event(event):
    """Infer a state only when one unambiguous physical action is present."""
    subtypes = event.get("msg_sub_types")
    if event.get("msg_type") != 1 or not isinstance(subtypes, list):
        return None
    codes = {
        HISTORY_STATUS_CODES[subtype]
        for subtype in subtypes
        if subtype in HISTORY_STATUS_CODES
    }
    if len(codes) != 1:
        return None
    code = codes.pop()
    result = {
        "lock_status": STATUS_LABELS[code],
        "lock_status_code": code,
        "occurred_at": event.get("occurred_at"),
        "message_index": event["index"],
    }
    if isinstance(content := event.get("content"), str) and content.strip():
        result["detail"] = content.strip()
    return result


def fetch_history(session, device, start=0, count=50, pages=1):
    if type(start) is not int or not 0 <= start <= 0x7fffffffffffffff:
        raise ValueError("消息游标必须是非负的 64 位整数")
    if type(count) is not int or not 1 <= count <= 50:
        raise ValueError("每页事件数量必须在 1 到 50 之间")
    if type(pages) is not int or not 1 <= pages <= 100:
        raise ValueError("读取页数必须在 1 到 100 之间")
    events = []
    seen_ids = set()
    cursor = start
    for page_number in range(1, pages + 1):
        reply = login.request_cloud("/msg/msgPush/v1/getMsg", {
            "deviceId": device["device_id"], "start": cursor, "direction": "up", "count": count,
        }, session["terminalUUID"], session["token"], service="message")
        if reply["error_code"]:
            raise login.CloudError(reply)
        result = reply.get("result")
        if not isinstance(result, dict) or result.get("deviceId") != device["device_id"]:
            raise ValueError("消息响应的设备 ID 不匹配")
        page = response_list(result, "msgs")
        for message in page:
            msg_id = message.get("msgId")
            index = optional_uint(message.get("index"))
            if not isinstance(msg_id, str) or not msg_id or index is None:
                raise ValueError("消息缺少有效的 msgId 或 index")
            if index > cursor and msg_id not in seen_ids:
                events.append(decode_event(message))
                seen_ids.add(msg_id)
        if page:
            next_cursor = optional_uint(page[-1]["index"])
            if next_cursor < cursor:
                raise ValueError("消息历史分页游标未前进")
            if next_cursor == cursor:
                # The cloud may return the inclusive boundary when there is
                # nothing newer. Do not re-emit it or poll the same page again.
                may_have_more = False
                break
            cursor = next_cursor
        may_have_more = len(page) >= count
        if not may_have_more:
            break
    return {
        **device,
        "source": "cloud_messages",
        "direction": "up",
        "start": start,
        "next_start": cursor,
        "may_have_more": may_have_more,
        "pages_fetched": page_number,
        "count": len(events),
        "events": events,
    }
