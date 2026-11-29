"""统一入口：APP_MODE 决定装配哪些服务。"""
from shared.app_factory import create_app

app = create_app()
