# S3-GRiTS

[English](README.md) · [数据获取与认证](DATA_ACCESS.md) · [观测字段](docs/slstr.md) · [存储结构](docs/cube.md) · [时序提取](docs/queries.md)

S3-GRiTS 面向不同地区构建本地 Sentinel-3 时空数据立方体。首版支持 **Sentinel-3A、3B 的 SLSTR 二级地表温度** 产品 `SL_2_LST___`，选用非近实时（NTC）版本。当前范围仅限这一类产品。

每个批次保留两层数据。Parquet 记录带经纬度的原生条带像元，Zarr v3 记录固定经纬网格上的过境时序。先按球面距离选最近的源像元，再质控，避免用附近的晴空温度填补云下空缺。每个目标格都能查到相应原始行列号、质量标志和实际匹配距离。

## 先看离线演示

在独立 Python 3.11 或更高版本环境中进入仓库，Windows 建议使用短路径。如果已下载 [v0.1.0rc1 预发布安装包](https://github.com/ottoKae/S3-GRiTS/releases/tag/v0.1.0rc1)，在下载目录中将第一条命令改为 `python -m pip install ./s3_grits-0.1.0rc1-py3-none-any.whl`。

```sh
python -m pip install .
s3-grits demo work/example
s3-grits validate work/example/batch --raw work/example/synthetic
```

打开 `work/example/series.png`，对比区域时序 `region.csv` 和单格时序 `point.csv`。这组数据为**合成示例**，12 次模拟过境中有一次白天全部被云覆盖。曲线保留缺口。再次运行演示请指定新目录。

## 从公开目录建库

以美国俄克拉荷马州一个 1° 窗口为例。左下角为西经 98°、北纬 36°，时间范围为 2023 年 6 月 1 日全天（UTC）。第一条命令仅查询目录，请先查看预计字节数。第二条将清单总量和含重试的累计产品请求量限制在 256 MiB 以内。

```sh
s3-grits inventory --grid -98 36 --start 2023-06-01 --end 2023-06-02 work/plan.json
s3-grits download work/plan.json work/raw --max-mib 256
s3-grits build work/raw work/batch --plan work/plan.json
s3-grits validate work/batch --raw work/raw
s3-grits query work/batch work/point.csv --point -97.09 36.12
s3-grits query work/batch work/region.csv --bounds -97.20 36.05 -97.02 36.20 --plot work/region.png
```

默认从 Microsoft Planetary Computer 按文件下载，不需要个人账户。镜像可能缺档，建议与 [Copernicus 官方目录](docs/cdse.md) 对照。通过 CDSE 下载完整产品需注册和认证，详见[数据获取说明](DATA_ACCESS.md)。

已有数据可直接将标准 `.SEN3` 目录或 `.SEN3.zip` 文件放在同一层，运行 `s3-grits build local-products work/local-batch --grid -98 36`。同一输入重复建库会校验现有成果。追加日期、换产品版本或修改算法时，使用新批次目录保留历史。

## 读取和解释结果

```python
from pathlib import Path
import zarr
from s3_grits.query import query

batch = Path("work/example/batch")
cube = zarr.open_group(batch / "cube.zarr", mode="r")
print(cube["lst_k"].shape, cube.attrs["bounds"])
print(query(batch, point=(-97.09, 36.12), phase="night")[0])
```

- 1° 窗口按 5° 父网格编号。固定网格为 EPSG:4326，每格 0.01°，北向上，共 100 × 100 个目标格。SLSTR 原始条带的名义采样间距约为 1 km。
- `covered` 表示是否匹配到源像元，`valid` 表示是否通过质控。即使温度有数值，也需结合 `valid` 使用。区域均值只计算合格目标格，需同时看有效比例。
- 每次过境独立存储，按产品标志拆分白天、夜间和未知状态。用 `--phase night` 选择夜间，用 `--platform S3B` 限定卫星。输出温度同时提供 K 和 °C。
- 热红外地表温度反映卫星可见表面的热辐射，植被覆盖区可能主要反映冠层。**当前不估算地下土温。** 保留过境时刻、角度、不确定度、云及地表标志，以及可用的植被和水汽辅助量，供以后与独立土温观测匹配。

[验收与发布范围](docs/validation.md) · [安全说明](SECURITY.md)。S3-GRiTS 自有代码采用 [MIT 许可](LICENSE)。Sentinel 原始观测和衍生产品的使用与署名请遵循[数据条款](DATA_ACCESS.md#attribution)。
