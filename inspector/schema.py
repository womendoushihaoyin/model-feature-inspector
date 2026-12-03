"""Pydantic schemas and metadata catalog for features.json v1.0."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


Severity = Literal["P0", "P1", "P2", "INFO"]
SourceChannel = Literal["fast_mesh", "deep_slice", "hybrid"]
RenderPrimitive = Literal[
    "face_highlight",
    "bbox_and_pin",
    "face_highlight_and_bbox",
    "z_band",
    "polylines",
    "span_lines",
    "corners_and_obb",
    "slender_guide",
]
ReviewStatus = Literal["pending", "confirmed", "false_positive", "missed"]


FEATURE_CATALOG: Dict[str, Dict[str, Any]] = {
    "F01_OVERHANG": {
        "label": "极限悬垂面",
        "scoring_items": ["① 连续梯度悬垂"],
        "color": "#f97316",
        "advice": "检查悬垂角度梯度，建议开启悬垂降速、加强风扇冷却或按角度阈值启用支撑。",
    },
    "F02_FLOATING_ISLAND": {
        "label": "悬垂孤岛",
        "scoring_items": ["② 悬垂孤岛"],
        "color": "#ef4444",
        "advice": "存在无下层托举的悬空起始点（一票否决高危项），必须开启树状/普通支撑托举。",
    },
    "F03_BRIDGE_SPAN": {
        "label": "无支撑桥接",
        "scoring_items": ["④ 桥接长度", "③ 多孔镂空"],
        "color": "#eab308",
        "advice": "存在较长无支撑水平跨距，建议优化桥接速度、桥接流量与风扇 100% 冷却。",
    },
    "F04_THIN_WALL_LOSS": {
        "label": "薄壳与切片丢失微特征",
        "scoring_items": ["⑤ 薄壳结构", "⑬ 微小特征"],
        "color": "#facc15",
        "advice": "存在接近或小于喷嘴线宽的薄壁/细针，建议启用 Arachne 墙生成器与薄壁检测，核查是否被切片吞噬。",
    },
    "F05_NARROW_GAP": {
        "label": "窄间隙 / 孔公差 / 铰链缝",
        "scoring_items": ["⑪ 5类孔公差", "⑫ 铰链模型"],
        "color": "#06b6d4",
        "advice": "检测到 0.05~0.45mm 窄配合间隙，建议调整 XY 孔洞/轮廓补偿、精细外壁顺序，并在活动关节处禁加支撑。",
    },
    "F06_BED_WARP_RISK": {
        "label": "底面翘曲长宽比与尖角",
        "scoring_items": ["⑦ 底部翘曲长宽比", "⑧ 大平面直角薄壁盒子"],
        "color": "#ec4899",
        "advice": "底面跨度/长宽比偏大或存在锐角尖角，易受热收缩翘边，建议加 Mouse-ear 防翘耳/Brim 并控制前几层散热。",
    },
    "F07_TALL_SLENDER": {
        "label": "瘦高与倾覆稳定度",
        "scoring_items": ["⑨ 瘦高模型（20:1）", "⑩ 穹顶和底部"],
        "color": "#8b5cf6",
        "advice": "模型高宽比大或重心支撑弱，高层易晃动产生振纹甚至倒件，建议加宽 Brim、降高层速度与加速度。",
    },
    "F08_SHALLOW_DOME": {
        "label": "浅斜面穹顶（台阶区）",
        "scoring_items": ["⑩ 穹顶和底部"],
        "color": "#38bdf8",
        "advice": "顶部存在浅斜面区域，常规层高易出现明显等高线台阶，建议开启自适应可变层高并增加顶层层数。",
    },
    "F09_MICRO_RELIEF": {
        "label": "浅浮雕 / 凹凸文字区",
        "scoring_items": ["⑭ 凹凸文字"],
        "color": "#14b8a6",
        "advice": "检测到顶面/表面精细凹凸微结构，建议关闭顶面熨烫（防抹平文字）并启用顶面单壁/Arachne。",
    },
    "F10_COMPLEX_DETAIL": {
        "label": "高频微纹理 & 多孔格栅",
        "scoring_items": ["⑥ 复杂表面", "③ 多孔镂空"],
        "color": "#a3e635",
        "advice": "表面微几何密集、短线段占比高，建议适度降低外壁加速度与拐角速度，关注散热防止细节糊化。",
    },
    "F11_SECTION_JUMP": {
        "label": "截面与层时间突变带",
        "scoring_items": ["⑱ 不规则模型"],
        "color": "#a855f7",
        "advice": "相邻层截面积或层时间急剧变化，易引发熔压/光泽突变（亮哑光分界或鼓包楞带），建议平滑外壁速度。",
    },
    "F12_SMALL_LAYER_TIME": {
        "label": "小层时间尖锥",
        "scoring_items": ["⑲ 小层时间尖锥"],
        "color": "#fb7185",
        "advice": "顶部连续多层单层时间极短，极易热量累积软化塌陷，建议提高最小层时间阈值并开启强制降速/抬升冷却。",
    },
    "F13_STRINGING_TRAVEL": {
        "label": "高频跨岛空移 & 多色切换",
        "scoring_items": ["⑳ 拉丝矩阵", "⑯ 多色小特征"],
        "color": "#60a5fa",
        "advice": "存在密集跨孤立岛屿空移或频繁换色，拉丝/渗色风险高，建议核查回抽参数、擦拭与擦料塔稳定性。",
    },
    "F14_SMOOTH_SEAM_VASE": {
        "label": "光滑曲面接缝 & 花瓶拓扑",
        "scoring_items": ["⑮ 连续不规则曲面", "⑰ 螺旋花瓶模型"],
        "color": "#34d399",
        "advice": "大面积光滑曲面缺少藏缝锐棱，需合理规划 Z-seam 位置；若满足单连通薄壳拓扑可评估开启螺旋花瓶模式。",
    },
}


class BedTransform(BaseModel):
    tx: float
    ty: float
    tz: float
    bed_size: List[float]


class ModelInfo(BaseModel):
    filename: str
    sha256: str
    normalized_stl_url: str
    triangle_count: int
    vertex_count: int
    submesh_count: int = 1
    is_watertight: bool = False
    is_multicolor_3mf: bool = False
    volume_mm3: float = 0.0
    surface_area_mm2: float = 0.0
    bed_transform: BedTransform
    bbox_min: List[float]
    bbox_max: List[float]
    dimensions_mm: List[float]


class SlicerContext(BaseModel):
    engine: str = "none"
    mode: str = "fast_only"
    status: Literal["pending", "running", "completed", "skipped", "failed"] = "pending"
    baseline_profile: str = "baseline_0.4nozzle_0.20lh_PLA_v1"
    elapsed_ms: Dict[str, int] = Field(default_factory=dict)
    layer_count: int = 0
    estimated_print_time_s: float = 0.0
    toolchanges: int = 0
    error: Optional[str] = None


class CameraHint(BaseModel):
    eye: List[float]
    target: List[float]


class RenderSpec(BaseModel):
    primitive: RenderPrimitive
    color: str
    bbox: Optional[List[List[float]]] = None  # [[minx,miny,minz], [maxx,maxy,maxz]]
    bboxes: Optional[List[List[List[float]]]] = None  # multiple cluster bboxes
    pin_points: Optional[List[List[float]]] = None
    face_indices: Optional[List[int]] = None
    z_ranges: Optional[List[List[float]]] = None  # [[z_min, z_max], ...]
    polylines: Optional[List[List[List[float]]]] = None  # [[[x,y,z], [x,y,z]], ...]
    camera_hint: Optional[CameraHint] = None


class ProcessReview(BaseModel):
    status: ReviewStatus = "pending"
    comment: str = ""
    updated_at: Optional[str] = None


class FeatureItem(BaseModel):
    id: str
    type: str
    label: str
    mapped_scoring_items: List[str]
    source: SourceChannel
    severity: Severity
    summary: str
    advice: str = ""
    metrics: Dict[str, Any] = Field(default_factory=dict)
    render: RenderSpec
    process_review: ProcessReview = Field(default_factory=ProcessReview)


class MissedFeatureNote(BaseModel):
    id: str
    scoring_item: str
    note: str
    created_at: str


class LayerPoint(BaseModel):
    z: float
    time_s: float
    extruded_e: float
    travels: int = 0


class InspectionReport(BaseModel):
    schema_version: str = "1.0"
    job_id: str
    created_at: str
    model: ModelInfo
    slicer_context: SlicerContext
    features: List[FeatureItem] = Field(default_factory=list)
    layer_profile: List[LayerPoint] = Field(default_factory=list)
    missed_notes: List[MissedFeatureNote] = Field(default_factory=list)


class ReviewUpdateRequest(BaseModel):
    status: ReviewStatus
    comment: str = ""


class MissedNoteRequest(BaseModel):
    scoring_item: str
    note: str
