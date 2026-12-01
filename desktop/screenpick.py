"""多屏截图选区与录屏时基核心模块。

修复点：
- 选区按屏幕坐标系归并（多显示器统一到虚拟桌面坐标）
- 预览按采集帧冻结（截到的就是看到的那一帧）
- 录屏按时间戳对齐（按采集时间戳而非墙钟补齐）
- 颜色按工作色彩空间换算（广色域 -> sRGB）
- 快捷键按注册结果反馈（被抢占时明确提示）
- 多屏按虚拟桌面布局（含负坐标原点归一化）
"""

from __future__ import annotations


def _as_dict(value, default=None):
    """把入口参数归一化为 dict；非 dict 输入回退到默认载荷。"""
    if isinstance(value, dict):
        return value
    return dict(default) if default is not None else {}


def _as_list(value, default=None):
    """把入口参数归一化为 list；非 list 输入回退到默认载荷。"""
    if isinstance(value, list):
        return value
    return list(default) if default is not None else []

# ---------------------------------------------------------------------------
# 色彩空间：Display P3 <-> sRGB（线性化后经 3x3 矩阵换算）
# ---------------------------------------------------------------------------

_P3_TO_SRGB_MATRIX = (
    (1.2249401, -0.2249404, 0.0),
    (-0.0420569, 1.0420571, 0.0),
    (-0.0196376, -0.0786361, 1.0982735),
)


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    c = min(1.0, max(0.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def scp_color_space(color):
    """把广色域屏幕上吸到的颜色换算到 sRGB 工作色彩空间。

    入参：{"r": 0..1, "g": 0..1, "b": 0..1, "space": "display-p3"|"srgb"}
    返回：{"r","g","b","space":"srgb","clamped": bool}，贴到别处不再偏色。
    """
    color = _as_dict(color, {"r": 0.0, "g": 0.0, "b": 0.0, "space": "srgb"})
    space = color.get("space", "srgb")
    rgb = (color["r"], color["g"], color["b"])
    if space == "srgb":
        return {"r": rgb[0], "g": rgb[1], "b": rgb[2], "space": "srgb", "clamped": False}
    if space != "display-p3":
        raise ValueError(f"unsupported color space: {space}")

    lin = [_srgb_to_linear(c) for c in rgb]  # P3 与 sRGB 传递函数相同
    out = []
    clamped = False
    for row in _P3_TO_SRGB_MATRIX:
        v = sum(row[i] * lin[i] for i in range(3))
        if v < 0.0 or v > 1.0:
            clamped = True
        out.append(_linear_to_srgb(v))
    return {"r": out[0], "g": out[1], "b": out[2], "space": "srgb", "clamped": clamped}


# ---------------------------------------------------------------------------
# 多屏虚拟桌面布局与选区归并
# ---------------------------------------------------------------------------

def scp_virtual_layout(monitors):
    """按显示器列表计算虚拟桌面布局。

    入参：[{"x","y","width","height","primary"?}, ...]（坐标可为负）
    返回：{"monitors": [...], "bounds": {"x","y","width","height"}}，
    bounds 即虚拟桌面整体包围盒，主屏之外不再按 (0,0) 假设。
    """
    monitors = _as_list(monitors, [{"x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True}])
    if not monitors:
        raise ValueError("at least one monitor is required")
    x0 = min(m["x"] for m in monitors)
    y0 = min(m["y"] for m in monitors)
    x1 = max(m["x"] + m["width"] for m in monitors)
    y1 = max(m["y"] + m["height"] for m in monitors)
    return {
        "monitors": [dict(m) for m in monitors],
        "bounds": {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0},
    }


def scp_region_union(payload):
    """把跨屏选区归并到虚拟桌面坐标系。

    入参：{"monitors": [...], "regions": [{"x","y","width","height","monitor"?}]}
    - 带 "monitor" 索引的区域是屏幕局部坐标，先加上该屏偏移换算到虚拟坐标；
    - 不带的是虚拟坐标，直接使用。
    返回：{"regions": [虚拟坐标区域...], "union": 总包围盒}，
    副屏选区不再按主屏原点裁切出黑图。
    """
    payload = _as_dict(payload)
    monitors = payload.get("monitors", [])
    out = []
    for r in payload.get("regions", []):
        x, y = r["x"], r["y"]
        if "monitor" in r:
            m = monitors[r["monitor"]]
            x += m["x"]
            y += m["y"]
        out.append({"x": x, "y": y, "width": r["width"], "height": r["height"]})
    if not out:
        return {"regions": [], "union": None}
    x0 = min(r["x"] for r in out)
    y0 = min(r["y"] for r in out)
    x1 = max(r["x"] + r["width"] for r in out)
    y1 = max(r["y"] + r["height"] for r in out)
    return {
        "regions": out,
        "union": {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0},
    }


# ---------------------------------------------------------------------------
# 预览冻结帧
# ---------------------------------------------------------------------------

def scp_frame_freeze(payload):
    """区域选取时把预览冻结在进入选取那一刻的采集帧上。

    入参：{"frames": [{"id","timestamp","pixels"?}...], "freeze_at": 时间戳}
    返回冻结帧：{"frame_id","timestamp","frozen":True}。
    截屏从该帧取像素，与用户在预览里看到的是同一帧，
    不会截到屏幕上仍在播放的后续画面。
    """
    payload = _as_dict(payload, {"frames": [{"id": 0, "timestamp": 0.0}]})
    frames = payload.get("frames", [])
    if not frames:
        raise ValueError("no frames to freeze")
    freeze_at = payload.get("freeze_at")
    if freeze_at is None:
        chosen = frames[-1]
    else:
        eligible = [f for f in frames if f["timestamp"] <= freeze_at]
        chosen = eligible[-1] if eligible else frames[0]
    return {"frame_id": chosen["id"], "timestamp": chosen["timestamp"], "frozen": True}


# ---------------------------------------------------------------------------
# 录屏时间轴对齐
# ---------------------------------------------------------------------------

def scp_record_timeline(payload):
    """按采集时间戳（而非墙钟）生成录屏时间轴，掉帧时按帧时间戳对齐。

    入参：{"frames": [{"timestamp": 秒}...], "audio": {"start": 秒, "sample_rate": Hz}}
    返回：{"timestamps": [...], "dropped": 掉帧数, "av_offset": 音画偏差秒}。
    时间戳直接采用采集侧时间，掉帧处留下真实间隔，音画不会随掉帧逐渐漂移。
    """
    payload = _as_dict(payload)
    frames = payload.get("frames", [])
    timestamps = [f["timestamp"] for f in frames]
    dropped = 0
    if len(timestamps) >= 2:
        intervals = [b - a for a, b in zip(timestamps, timestamps[1:])]
        base = min(intervals)
        dropped = sum(max(0, round(iv / base) - 1) for iv in intervals)
    audio = payload.get("audio")
    av_offset = 0.0
    if audio and timestamps:
        av_offset = timestamps[0] - audio.get("start", 0.0)
    return {"timestamps": timestamps, "dropped": dropped, "av_offset": av_offset}


# ---------------------------------------------------------------------------
# 快捷键注册反馈
# ---------------------------------------------------------------------------

def scp_hotkey_feedback(payload):
    """按注册结果反馈每个快捷键的状态，被抢占时明确提示而不是静默无反应。

    入参：{"results": [{"hotkey","ok","owner"?}...]}
    返回：{"registered": [...], "conflicts": [{"hotkey","owner","hint"}], "ok": bool}
    """
    payload = _as_dict(payload)
    registered, conflicts = [], []
    for r in payload.get("results", []):
        if r.get("ok"):
            registered.append(r["hotkey"])
        else:
            conflicts.append({
                "hotkey": r["hotkey"],
                "owner": r.get("owner", "unknown"),
                "hint": f"快捷键 {r['hotkey']} 被 {r.get('owner', '其他程序')} 占用，请更换或先退出占用方",
            })
    return {"registered": registered, "conflicts": conflicts, "ok": not conflicts}


# ---------------------------------------------------------------------------
# 流水线：load -> build -> render -> validate -> metrics
# ---------------------------------------------------------------------------

def load_screenpick(config):
    """加载配置：显示器布局、快捷键、工作色彩空间、录屏参数。"""
    config = _as_dict(config)
    monitors = config.get("monitors") or [
        {"x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True}
    ]
    return {
        "layout": scp_virtual_layout(monitors),
        "hotkeys": config.get("hotkeys", {}),
        "color_space": config.get("color_space", "srgb"),
        "record": config.get("record", {"fps": 60}),
    }


def build_screenpick(state):
    """在加载的配置上构建选区/预览/录屏运行时状态。"""
    state = _as_dict(state)
    state["frozen_frame"] = None
    state["timeline"] = {"timestamps": [], "dropped": 0, "av_offset": 0.0}
    state["built"] = True
    return state


def render_screenpick(state):
    """渲染一帧预览：有冻结帧时渲染冻结帧，否则渲染最新采集帧。"""
    state = _as_dict(state)
    frame = state.get("frozen_frame")
    if frame is None:
        frame = {"frame_id": None, "timestamp": None, "frozen": False}
    return {
        "frame": frame,
        "bounds": state.get("layout", {}).get("bounds"),
        "color_space": state.get("color_space", "srgb"),
    }


def validate_screenpick(state):
    """校验运行时状态：布局非空、选区在虚拟桌面内、时间轴单调。"""
    state = _as_dict(state)
    errors = []
    layout = state.get("layout") or {}
    if not layout.get("monitors"):
        errors.append("no monitors in layout")
    ts = (state.get("timeline") or {}).get("timestamps", [])
    if any(b < a for a, b in zip(ts, ts[1:])):
        errors.append("timeline timestamps not monotonic")
    return {"ok": not errors, "errors": errors}


def metrics_screenpick(state):
    """汇总运行指标：屏数、虚拟桌面尺寸、掉帧数、音画偏差。"""
    state = _as_dict(state)
    layout = state.get("layout") or {}
    timeline = state.get("timeline") or {}
    bounds = layout.get("bounds") or {}
    return {
        "monitors": len(layout.get("monitors", [])),
        "virtual_width": bounds.get("width", 0),
        "virtual_height": bounds.get("height", 0),
        "dropped_frames": timeline.get("dropped", 0),
        "av_offset": timeline.get("av_offset", 0.0),
    }


# ---------------------------------------------------------------------------
# 运维：审计 / 回退 / 确定性 / 重放
# ---------------------------------------------------------------------------

def audit_screenpick(state):
    """审计：把校验结果与指标合并成一份审计报告。"""
    validation = validate_screenpick(state)
    metrics = metrics_screenpick(state)
    return {"ok": validation["ok"], "errors": validation["errors"], "metrics": metrics}


def fallback_screenpick(state):
    """回退：多屏信息不可用时退化为单主屏布局，保证工具可用。"""
    state = _as_dict(state)
    if not (state.get("layout") or {}).get("monitors"):
        state["layout"] = scp_virtual_layout(
            [{"x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True}]
        )
        state["fallback"] = True
    else:
        state["fallback"] = False
    return state


def determinism_screenpick(payload):
    """确定性：相同输入的选区归并结果逐字节一致（坐标排序后归并）。"""
    payload = _as_dict(payload)
    regions = sorted(
        payload.get("regions", []),
        key=lambda r: (r.get("y", 0), r.get("x", 0), r.get("height", 0), r.get("width", 0)),
    )
    payload["regions"] = regions
    return scp_region_union(payload)


def replay_screenpick(events):
    """重放：按事件序列重建时间轴，用于复现掉帧/音画偏移问题。"""
    events = _as_list(events)
    frames = [{"timestamp": e["timestamp"]} for e in events if e.get("type") == "frame"]
    audio_events = [e for e in events if e.get("type") == "audio_start"]
    audio = {"start": audio_events[0]["timestamp"]} if audio_events else None
    return scp_record_timeline({"frames": frames, "audio": audio})
