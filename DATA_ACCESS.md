# Data access · 数据获取

The initial source is [Copernicus Sentinel-3 SLSTR Level-2 LST](https://sentiwiki.copernicus.eu/web/slstr-products), product `SL_2_LST___`, non-time-critical (NTC). Both routes use provider NetCDF files. A small region can intersect a large granule. Inventory footprints indicate potential coverage only.

| Route | Inventory | Download | Files |
|---|---|---|---|
| `--provider pc` (default) | [Microsoft Planetary Computer STAC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-3-slstr-lst-l2-netcdf) | Public access using a [temporary SAS](https://planetarycomputer.microsoft.com/docs/concepts/sas/) | Selected NetCDF components and original manifest |
| `--provider cdse` | [CDSE OData](https://documentation.dataspace.copernicus.eu/APIs/OData.html) | [Free CDSE registration](https://dataspace.copernicus.eu/) and a [short-lived access token](https://documentation.dataspace.copernicus.eu/APIs/Token.html) in `CDSE_ACCESS_TOKEN` | Full product ZIP |
| Local | Standard SEN3 names | No network or account | SEN3 directories or ZIP files |

默认的 Planetary Computer 路径匿名请求临时签名，签名在内存中使用，无需提供个人密码。选择 CDSE 可以核对官方目录或下载完整 ZIP。请按官方指南自行登录并将令牌放在当前进程的环境变量 `CDSE_ACCESS_TOKEN` 中。不要把令牌发给其他人，也不要写入脚本或 Git。已有原始产品可离线导入。

## Check completeness before download

Run the same inventory request for each provider and compare product names, sensing dates and orbits. Archive coverage and versions can differ. For example, a complete calendar of dates does not imply that all passes are present. Never silently merge provider inventories.

```sh
s3-grits inventory --provider pc --grid -98 36 --start 2023-06-01 --end 2023-07-01 work/pc.json
s3-grits inventory --provider cdse --grid -98 36 --start 2023-06-01 --end 2023-07-01 work/cdse.json
```

PC selects nine files per granule, including time indices, ancillary fields and geolocation for angles. `--core` on inventory limits PC to four required NetCDF files and the manifest, so angles and some ancillary variables will be unavailable. A selected directory is a **subset** of the original package. Its original XML can refer to omitted files.

The CLI checks the **planned total size** against `--max-mib`, including cached items in the estimate. It also reserves bytes before each product request. PC reserves the remaining byte range. CDSE reserves the full ZIP because the server may restart instead of resuming. Failed requests retain their reservations. A verified cache hit costs nothing extra. The reported `reserved_bytes` is conservative. It excludes catalogue searches, signing calls, protocol overhead and disk space for outputs.

Preserve the hidden `.s3-budget-*.json` ledger in the raw directory. It covers one provider and the same set of product names and sizes across CLI runs, including retries. Use one process per destination. Changing the selection or location creates a separate budget. Direct Python calls must pass a shared `reserve` callback to enforce the same control. Only increase a limit after checking the remaining allowance.

Reuse the same plan and directory to resume. The tool checks reported byte ranges, sizes and provider MD5 values. A digest mismatch stops the operation. Keep suspect files separately before a clean download. See [CDSE details](docs/cdse.md) and [security](SECURITY.md).

命令行先核验清单总量，再逐请求预留额度。重试和中断会消耗额度，已验证的缓存无需再计费。保留原清单与原始目录中的隐藏记录，可跨运行延续限额。预留量不代表实际网络流量，也不包含目录、签名和协议开销。

## Attribution

The [GRiTS Noncommercial Software License 1.0](LICENSE) covers the project's own software. Sentinel observations and derived data remain subject to the [Copernicus terms](https://dataspace.copernicus.eu/terms-and-conditions), [attribution guidance](https://documentation.dataspace.copernicus.eu/FAQ.html) and applicable [Microsoft service terms](https://planetarycomputer.microsoft.com/terms). When sharing a derived grid or plot, include the appropriate data year and processing description, e.g. “Contains modified Copernicus Sentinel data 2023”. Credit the access provider.

[GRiTS 非商业软件许可 1.0](LICENSE)适用于项目自有代码。使用 Sentinel 观测和衍生数据时，遵循 Copernicus 数据条款及相应平台的服务条款。发布衍生网格或图件时，注明来源、获取平台、数据年份和处理步骤。
