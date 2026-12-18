# N2SQL

独立的企业级自然语言数据查询 Python 引擎，无需 Web 服务。

## 安装与快速开始

需要 Python 3.12 或更新版本。在仓库根目录运行：

```sh
uv build --wheel
python -m pip install dist/n2sql-0.2.0-py3-none-any.whl
```

下面从结构化查询生成 PostgreSQL 候选 SQL，不连接数据库，也不调用模型。

```python
import asyncio
from n2sql import Catalog, N2SQL, QueryRequest, RequestContext, StructuredQuery

async def main():
    catalog = Catalog.from_ddl(
        "CREATE TABLE items (id INTEGER PRIMARY KEY, quantity INTEGER)",
        "demo", "postgres", "16",
    )
    asset = catalog.assets[0]
    context = RequestContext("demo", frozenset({asset.id}))
    request = QueryRequest(
        "查看库存", context, structured=StructuredQuery(asset.id, fields=("quantity",))
    )
    plan = await N2SQL(metadata=catalog).generate(request)
    print(plan.status, plan.sql)

asyncio.run(main())
```

- [接口、数据字典、模型与模板](docs/api/usage.md)
- [架构与责任边界](docs/architecture/overview.md)
- [案上迁移指南](docs/integration/anshang.md)
- [独立安装验证与限制](docs/reports/final-verification.md)
- [研发进度](docs/reports/progress.md)

`uv sync` 安装开发依赖，`uv run pytest` 执行测试。运行 `sh scripts/verify_install.sh` 可在仓库外新建临时环境验证 Wheel、无 Vanna 依赖、真实合成 SQLite 执行及拒绝未配置授权的调用。

示例与评测数据均为合成数据。许可证由仓库所有者决定，未经授权不发布至公共软件包索引。

- [第二轮整改报告（含未通过项）](docs/reports/round2/final-report.md)
