"""DeskFlow 内部 IT 服务台 —— 后端包。

契约源：requirements/requirements.json（REQ/AC/BR）、product/contracts.md（实体与接口契约）。
入口：``app.main:app``（模块级 FastAPI 实例）；应用工厂 ``app.main.create_app(db_path=None, *, seed=True)``。
"""

__version__ = "1.0.0"
