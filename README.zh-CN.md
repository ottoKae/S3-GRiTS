<p align="center"><img src="assets/logo.svg" width="164" alt="S3-GRiTS · 卫星轨道环绕太阳、地形和温度计"></p>
<p align="center">
  <strong>在本地构建 Sentinel-3 地表温度数据立方体。</strong><br>
  <em>一次建库，追踪多年昼夜变化。</em>
</p>
<p align="center"><a href="README.md">English</a> | <strong>简体中文</strong></p>
<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11+"></a>
  <a href="#快速开始"><img src="https://img.shields.io/badge/CLI-s3--grits-FE7402" alt="s3-grits CLI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GRiTS%20NC%201.0-226476" alt="GRiTS 非商业软件许可 1.0"></a>
</p>
<p align="center">
  <a href="docs/slstr.md"><img src="https://img.shields.io/badge/Sentinel--3-SLSTR%20L2-042566" alt="Sentinel-3 SLSTR L2"></a>
  <a href="docs/cube.md"><img src="https://img.shields.io/badge/Zarr-v3-117971" alt="Zarr v3"></a>
  <a href="docs/cube.md#files-in-a-completed-batch"><img src="https://img.shields.io/badge/Parquet-6B51A3" alt="Parquet"></a>
</p>

<p align="center"><a href="#武汉地表温度的昼夜变化">武汉</a> · <a href="#产品与变量">产品</a> · <a href="#数据立方体结构">立方体</a> · <a href="#数据质量与时间序列">质量与时序</a><br>
<a href="#快速开始">上手</a> · <a href="#脚本示例">脚本</a> · <a href="#ai-agent">AI Agent</a> · <a href="#文档与引用">文档</a></p>

---

🌡️ **[S3-GRiTS](https://github.com/ottoKae/S3-GRiTS)** 按卫星过境记录地表温度，属于 [GRiTS Data Cubes](https://github.com/ottoKae/GRiTS_Data_Cubes_Agent/blob/main/README.zh-CN.md) 系列。<br>
🌍 从 Microsoft Planetary Computer 匿名取件，或用 [CDSE](DATA_ACCESS.md) 账户下载整包。<br>
📦 用 Parquet 保留原生条带像元，用 Zarr v3 保存固定格网和质量标志。<br>
📈 提取单格或区域时序，核对合格格数，回查源像元。

## 武汉地表温度的昼夜变化

汉口样区哪个月的白天地表温度最高？从 2018 年 5 月到 2026 年 11 月，白框内的白天月中位数在 **2022 年 8 月** 达到 **42.1 °C**，当月夜间为 **31.9 °C**。

<p align="center">
  <a href="assets/wuhan-lst-2018-2026.zh-CN.png">
    <picture>
      <source media="(max-width: 600px)" srcset="assets/wuhan-lst-2018-2026-mobile.zh-CN.png">
      <img src="assets/wuhan-lst-2018-2026.zh-CN.png" alt="武汉 2022 年 8 月白天地表温度地图与汉口白框内 3 × 3 格的多年昼夜曲线。竖线和色带边框标出同一个月。">
    </picture>
  </a>
</p>

<p align="center"><a href="assets/wuhan-lst-2018-2026.zh-CN.png">高清横图</a> · <a href="assets/wuhan-lst-2018-2026-mobile.zh-CN.png">手机竖图</a> · <a href="docs/usage.zh-CN.md#汉口样区与月统计">查看窗口与时间口径</a></p>

**图例**　地图展示武汉各格点在 2022 年 8 月的白天地表温度中位数（°C）。曲线只统计白框内的 **3 × 3 格**，橙线为白天（100 个有效月），蓝线为夜间（101 个有效月）。色带每列代表一个月，每组从上到下依次为上旬、中旬和下旬。

<details>
<summary>数据来源、统计方法和观测空档</summary>

- 图中使用 CDSE Sentinel Hub 的 0.01° 服务网格。窗口中心为东经 114.255°、北纬 30.605°。市界仅作定位参考。
- 每次过境按昼夜分别统计，至少 2 格通过质控才计算等权均温。折线和色带分别取每月、每旬过境均温的中位数。阴影覆盖第 25 至 75 百分位。高亮月有 17 次白天、12 次夜间合格过境。
- 2019 年 2 月白天没有合格过境。2020 年 3 月和 4 月服务未返回场景，图中保留断点。不同月份的有效格数和过境次数会变化。
- 首图独立汇总服务端样本，按 `CONFIDENCE`、服务掩膜、温度和不确定度筛选。安装包从原生条带建库，另查贝叶斯云标志和反演异常。两种处理的覆盖率与月中位数可能不同。
- Contains modified Copernicus Sentinel data 2018–2026. 数据由 CDSE Sentinel Hub 提供。[数据使用与署名](DATA_ACCESS.md#attribution)

</details>

## 产品与变量

Sentinel-3A/B 的 SLSTR 二级地表温度产品 **`SL_2_LST___`** 采用非近实时处理（NTC）。原生天底观测条带的采样间距约 1 km，有经纬度的每个像元都能定位。卫星看到的是地表或冠层的辐射温度，不能直接解读为气温或地下 5 cm 土温。

| 源文件 | 保留的观测量 |
| --- | --- |
| `LST_in.nc` | `lst_k` 为地表温度，`uncertainty_k` 为总不确定度，均为 K。`exception` 记录反演异常。 |
| `geodetic_in.nc` | `latitude`、`longitude` 是源像元中心（度）。格网中心另存为 `lat`、`lon`。 |
| `flags_in.nc` | 保留云、贝叶斯云检验、指向与置信度标志。`day` 取 1、0、−1，分别为昼、夜、未分类。 |
| `time_in.nc` | `time_us` 自 1970 年起按 UTC 微秒计。`pixel_time` 标明使用重建的像元时刻还是行时刻。 |

[可选辅助层与标志位](docs/slstr.md)包括 NDVI、植被覆盖度、水汽和观测几何。跨处理版本比较时先核对字段和掩膜。

## 数据立方体结构

**初始目标格网参考**　以 EPSG:4326 的整度西南角定位 1° × 1° 窗口。`N36_W098` 从西经 98°、北纬 36° 起，北向上划成 100 × 100 个 0.01° 格，行号向南、列号向东递增。各格实际面积随纬度变化。

<p align="center">
  <a href="assets/swath-cube.zh-CN.svg">
    <picture>
      <source media="(max-width: 600px)" srcset="assets/swath-cube-mobile.zh-CN.svg">
      <img src="assets/swath-cube.zh-CN.svg" width="100%" alt="离线模拟，非武汉实测。每次过境匹配 1,000 米内最近的源像元中心，再做质控。200 格中有 189 格通过筛选，贡献第一天的均温。">
    </picture>
  </a>
</p>

图中使用[离线模拟](#快速开始)。每次过境先在 1,000 m 内找最近的源像元中心，再做质控。最近像元有云时保留空档。多个格子可能指向同一源像元。

- **保留原值**　`native/*.parquet` 按过境保存区域内原生记录，包括被剔除的像元。用 `source_id`、`source_row` 和 `source_col` 回查。
- **按过境堆叠**　`cube.zarr` 的轴为 `(observation, y, x)`，每块 `(1, 100, 100)`。按卫星、周期和相对轨道归并同次过境的分景。
- **更新批次**　`catalog.parquet` 记录过境，`sources.parquet` 记录输入。相同输入可核验复用。新增日期另建批次，合并前核对交界处的重复过境。[格网与文件](docs/cube.md)

## 数据质量与时间序列

查询按 UTC 过境起始时刻筛选，按产品标志区分昼夜。每行的 `time_utc` 是合格格点观测时刻的中位数。`lst_c` 是这些格点的等权均温（°C）。`valid_fraction` 用该时段合格格数除以**全部选中格数**。

| 读到的状态 | 怎样解释 |
| --- | --- |
| `ok` | 先看 `covered`，再看 `valid`。仅有 `lst_k` 数值不足以判定合格。 |
| `no_valid` | 有匹配，全部未通过质控。用 `qa_reason` 检查云、时间或反演异常等原因。 |
| `no_coverage` | 所选范围没有匹配覆盖。两种空档都留空，不能填成 0 °C。 |

**一次均温能代表多少地方？** 在下文同一矩形内，2023 年 6 月 1 日 Sentinel-3A 白天过境的归档实测覆盖全部 200 格，仅 28 格（14%）通过质控。均温只代表这 28 格。武汉首图另用服务格网和月统计，昼夜分别汇总，两个中位数来自不同组的过境。

## 快速开始

进入这份[源码](https://github.com/ottoKae/S3-GRiTS)的根目录，使用独立的 Python 3.11 或更高版本环境。Windows 用户建议使用短路径。安装后即可离线运行示例，无需遥感数据账户。

```sh
python -m pip install .
s3-grits demo work/example
s3-grits validate work/example/batch --raw work/example/synthetic
```

打开 `work/example/series.png`，对照同目录的 `region.csv` 和 `point.csv`。示例模拟了 12 次过境，其中一次白天过境时整个区域都被云遮挡。验证结果应包含 `observations: 12`、`synthetic: true` 和 `replayed: true`。重跑演示请换一个新目录。

[查目录与预算](docs/usage.zh-CN.md#数据获取与下载) · [从清单建库](docs/usage.zh-CN.md#构建立方体) · [导入本地 SEN3](docs/usage.zh-CN.md#已有本地产品) · [汉口月统计](docs/usage.zh-CN.md#汉口样区与月统计)

## 脚本示例

沿用示例批次。下面的脚本先定位夜间单格，再输出固定矩形的每次白天过境。经纬度顺序为西、南、东、北。

```python
from pathlib import Path

import zarr
from s3_grits.query import query

batch = Path("work/example/batch")
cube = zarr.open_group(batch / "cube.zarr", mode="r")
print(cube["lst_k"].shape, cube.attrs["bounds"])
rows = query(batch, point=(-97.065, 36.665), phase="night")
print(rows[0]["time_utc"], rows[0]["lst_c"], rows[0]["status"])

box = (-97.20, 36.60, -97.00, 36.70)
for row in query(batch, bounds=box, phase="day"):
    print(row["start"], row["status"], row["valid_count"], row["lst_c"])
```

模拟数据形状为 `(12, 100, 100)`。6 次白天过境中，5 次有合格值。6 月 1 日为 **24.26 °C**（189/200 格，94.5%），6 月 3 日全云，保留 `no_valid`。可用[命令行导出 CSV 和曲线](docs/usage.zh-CN.md#查询时间序列)。

## AI Agent

安装后，有本地终端权限的 Agent 可直接调用 `s3-grits`。下面的[目录预检](docs/usage.zh-CN.md#数据获取与下载)需要联网，只在新路径写入清单。下载前另行确认预算。

> 用 S3-GRiTS 查询 2023 年 6 月 1 日 UTC 当天、西南角为西经 98°、北纬 36° 的 1° 网格。使用默认数据源，只生成一个新清单。告诉我产品数、总 MiB 和是否超过 256 MiB。不要下载产品或读取凭据。

## 文档与引用

**[GRiTS 非商业软件许可 1.0](LICENSE)**　自有代码从本版（`0.1.0rc2`）起免费用于非商业科研、教学和个人项目。**禁止商用及有偿交付**，包括高校承接的有偿委托项目、企业内部商业运营和收费 API。旧版及第三方材料保留原有条款。

[操作指南](docs/usage.zh-CN.md) · [查询字段](docs/queries.md) · [问题反馈](https://github.com/ottoKae/S3-GRiTS/issues)<br>
[观测字段与质控](docs/slstr.md) · [验收与开发](docs/validation.md) · [安全说明](SECURITY.md) · [数据获取与署名](DATA_ACCESS.md#attribution)

使用 Sentinel 观测和衍生图件时，请遵循 [Copernicus 数据条款](DATA_ACCESS.md#attribution)，注明数据年份、获取平台和处理方法。
