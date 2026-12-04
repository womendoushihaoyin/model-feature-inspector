# Model Feature Inspector (3D 模型工艺特征体检与可视化标框工具)

面向 3D 打印工艺团队与 AI 切片助手的独立模型特征体检工具：自动识别 `.stl / .3mf` 模型中肉眼难以察觉的工艺风险特征，在浏览器 Three.js 3D 视口中分层高亮/框选，并支持工艺侧真值标定（框对了 / 误报 / 漏框）。

## 核心架构（Fast + Deep 双通道）

1. **统一坐标归一化（`normalizer.py`）**：将输入模型自动贴床（`Z=0`）并居中至打印平台，生成规范化的 `normalized.stl` 供前端 Three.js 与切片器共同消费，确保 3D 框选与 G-code 路径零错位。
2. **通道 A · Fast Mesh 几何分析（`mesh_analyzer.py`，~0.5–2s）**：提取悬垂分级、悬垂孤岛、薄壁 SDF、3D 窄间隙（孔公差/铰链缝）、底面翘曲长宽比与尖角、瘦高稳定度、浅斜面穹顶、浅浮雕微结构、高频复杂纹理与花瓶拓扑。
3. **通道 B · Deep 切片引擎分析（`slicer_runner.py` + `gcode_analyzer.py`）**：自动探测并无头调用本机 `Snapmaker Orca` / `OrcaSlicer` / `BambuStudio` CLI，锁定统一基准工艺 Profile 进行切片，解析 G-code 结构化注释提取无支撑桥接跨距、真实层时间尖锥、截面/流速突变带、跨岛空移拉丝线束、换色频次、Z-seam 落点，并与原始 Mesh 轮廓做差集定位**切片丢失的薄壁/微特征**。

## 快速开始

```bash
# 1. 创建环境并安装依赖
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e ".[dev]" rtree

# 2. 启动 Web 3D 体检工具（默认 http://127.0.0.1:8765）
mfi serve

# 3. 命令行单模型体检或批量扫描测试库
mfi inspect samples/benchmark_combo.stl --out report.json
mfi batch ./my_models_dir --out-dir ./batch_reports

# 4. 一键打包为独立 macOS 桌面应用 (.app + .dmg，无需目标机器安装 Python)
uv pip install -e ".[desktop]"
./packaging/build_macos.sh
# 产出：
#   dist/Model Feature Inspector.app
#   dist/Model-Feature-Inspector-macOS-arm64.dmg
```

## 文档与教程

- **图文使用教程（单文件离线 HTML，可直接发给工艺团队打开）**：[docs/user-guide.html](docs/user-guide.html)
- **14 项原子特征几何定义白皮书（含几何原理图 + 工艺 20 维映射）**：[docs/feature-definitions.html](docs/feature-definitions.html)
- **技术方案与交互设计 RFC**：[docs/tech-proposal.html](docs/tech-proposal.html)

### 界面预览

![主界面与悬垂孤岛 3D 标框](docs/assets/01-overview-island.png)
![逐层层时间曲线联动 Z 剖面切层](docs/assets/03-zband-clipping.png)
