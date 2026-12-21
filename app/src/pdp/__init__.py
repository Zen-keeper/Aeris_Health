"""Full-Stack App - Variant PDP 应用包（内部包名 pdp）。

分层结构：
    web  (HTTP 接入与路由)  ->  service (业务编排)  ->  models (数据模型与校验)

具体页面、接口与外部依赖待 Variant PDP 需求明确后补充。
"""

__all__ = ["errors", "models", "service", "web"]
