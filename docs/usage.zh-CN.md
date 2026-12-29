# S3-GRiTS 从清单到时间序列

[中文首页](../README.zh-CN.md) · [English](usage.md)

在与[离线示例](../README.zh-CN.md#快速开始)相同的工作目录运行。前三节使用本地条带立方体。最后一节解释武汉案例的独立处理方法。

| 想做什么 | 从哪里开始 |
|---|---|
| 先试用已建好的示例立方体 | [查询时间序列](#查询时间序列) |
| 为一个区域保留原生像元和质量标志 | [查询产品清单](#数据获取与下载)，再[建库](#构建立方体) |
| 已有 `.SEN3` 或 `.SEN3.zip` | [直接从本地文件建库](#已有本地产品) |
| 理解案例中各月的含义 | [汉口样区与月统计](#汉口样区与月统计) |

## 数据获取与下载

| 数据源 | 获取方式与账户 |
| --- | --- |
| Microsoft Planetary Computer | 默认下载所需 NetCDF 文件和清单，匿名获取临时签名。 |
| [CDSE](https://dataspace.copernicus.eu/) | Copernicus Data Space Ecosystem 的公开目录可直接查询。下载整个产品 ZIP 需要 CDSE 访问令牌。 |

以下示例查询美国俄克拉荷马州的一个 1° 网格。参数依次为西南角经度、纬度。时间按 UTC 计算，包含起始日，不包含结束日。创建清单时请使用新文件名。

```sh
s3-grits inventory --grid -98 36 --start 2023-06-01 --end 2023-06-02 work/plan.json
```

先查看返回的 `products` 和 `bytes`。清单只说明产品足迹与网格相交，不能保证当天有晴空观测。清单非空且总量不超过 256 MiB 时，才执行下面的下载命令。

```sh
s3-grits download work/plan.json work/raw --max-mib 256
```

使用相同清单和目录重跑可复用已校验的文件。续传取决于数据源与服务器的分段响应。保留未完成文件和隐藏的预算记录，失败与重试也会计入限额。

<details>
<summary>切换数据源、认证与下载限额</summary>

- 默认清单可加 `--core`，只取四个核心 NetCDF 文件和清单，部分辅助字段将不可用。本工具要求单个 Planetary Computer 文件小于 256 MiB。
- 获取完整产品时，在 `inventory` 命令加入 `--provider cdse`，换用新的清单和下载目录。先核对两个目录的产品版本与覆盖范围。
- 按[认证指南](../DATA_ACCESS.md)把对应服务的短期访问令牌设为当前进程的 `CDSE_ACCESS_TOKEN`。不要把密码、客户端密钥或令牌写入仓库或发送给 Agent。
- `--max-mib` 同时限制清单总量和同一计划的累计产品请求预留量。Planetary Computer 按剩余字节预留，CDSE 按整个 ZIP 预留。[下载与恢复规则](cdse.md)

</details>

## 构建立方体

下载完成后，用同一份清单建库，再从原始文件重新计算并核验结果。

```sh
s3-grits build work/raw work/batch --plan work/plan.json
s3-grits validate work/batch --raw work/raw
```

每个批次覆盖一个 1° × 1° 窗口，采用 EPSG:4326，北向上，包含 100 × 100 个 0.01° 目标格。SLSTR 原生条带的名义采样间距约为 1 km。每次过境先在 1,000 m 内找最近的源像元中心，再对匹配结果做质控。最近像元被云遮挡时，该格保留质量标志和空档。

### 已有本地产品

将标准命名的 `.SEN3` 目录或 `.SEN3.zip` 文件直接放在 `local-products/` 下。根据产品覆盖范围修改网格西南角坐标。

```sh
s3-grits build local-products work/local-batch --grid -98 36
s3-grits validate work/local-batch --raw local-products
```

### 一个批次里有什么

| 路径 | 内容 |
|---|---|
| `cube.zarr/` | Zarr v3 数组，按过境、行、列组织温度、时间、质量标志与匹配距离 |
| `native/*.parquet` | 区域原生像元，含经纬度、原始行列号和未通过质控的记录 |
| `catalog.parquet` | 每次过境的平台、轨道、时间和有效格数 |
| `sources.parquet` | 源产品、处理基线、组件和输入摘要 |
| `checksums.json` | 批次内其余文件的 SHA-256 校验值 |

同一输入重跑会验证并复用已有批次。增加日期或更换产品版本时，新建批次目录。合并多个批次的时序前，先核对边界日期是否有重复过境。详见[网格与存储结构](cube.md)。

## 查询时间序列

下面两条命令直接使用离线示例。第一条取单格夜间观测，第二条取包含该格的 200 格矩形区域，绘出每次白天过境的均温与有效格比例。查询上一步下载的数据时，把 `work/example/batch` 换成 `work/batch`。每次导出都要选用批次目录外的新文件名。

```sh
s3-grits query work/example/batch work/night.csv --point -97.065 36.665 --phase night
s3-grits query work/example/batch work/day.csv --bounds -97.20 36.60 -97.00 36.70 --phase day --plot work/day.png
```

`--point` 按经度、纬度选取所在格，`--bounds` 按西、南、东、北选取格心。可用 `--platform S3B` 限定卫星。区域均温只使用合格格点，读取 `lst_c` 时请同时查看 `valid_fraction`。`no_valid` 表示有覆盖但没有合格值，`no_coverage` 表示没有匹配覆盖。[完整字段与查询规则](queries.md)

[在 Python 中复核一次过境](../README.zh-CN.md#脚本示例)

## 汉口样区与月统计

[武汉图](../README.zh-CN.md#武汉地表温度的昼夜变化)以东经 114.255°、北纬 30.605° 为中心，选取 3 × 3 个 0.01° 格点。样区外缘为东经 114.24° 至 114.27°、北纬 30.59° 至 30.62°。图中使用 CDSE Sentinel Hub 服务端样本。它们与本工具从原生条带选取的像元有不同的质量字段。

1. 按观测标志分昼夜，核对服务掩膜、`CONFIDENCE`、温度和不确定度。每次过境至少有两格合格才取等权均温。
2. 分别计算白天和夜间各次合格过境均温的月中位数。2022 年 8 月白天有 17 次合格过境，夜间有 12 次，对应 42.1 °C 和 31.9 °C。
3. 在 2018 年 5 月至 2026 年 11 月的 103 个月中，白天有 100 个合格月，夜间有 101 个。没有可用值的月份留空。

如果已有以东经 114°、北纬 30° 为西南角的本地批次，在[查询](#查询时间序列)中使用 `--bounds 114.24 30.59 114.27 30.62` 选取相同范围。按 `--phase day` 和 `--phase night` 分开导出，核对 `valid_count` 与 `valid_fraction`。原生产品另含反演异常码，数值可能与首图不同。
