# 部署宿主与操作系统说明

## 结论

- **应用运行在 Linux**：所有服务镜像都是 `python:3.11-slim`（Debian），运行在 WSL2 的 Linux 内核上。
- **开发宿主是 Windows**：Windows 提供桌面与文件系统，WSL2 提供 Linux 内核与 Docker 引擎。
- **生产宿主应是 Linux**：这是行业默认，原因见下表。

## 为什么行业服务器用 Linux

| 维度 | Linux 宿主 | Windows + WSL2 |
|---|---|---|
| 内核/IO/cgroup 可调 | 直接 | 隔一层虚拟机 |
| 常驻开销 | 无 GUI，几百 MB | 桌面 + WSL VM，数 GB |
| 运维生态 | systemd、K8s、Prometheus 原生 | 需桥接 |
| 补丁与重启 | 可控 | Windows 更新可能重启 WSL |
| 授权成本 | 免费 | 需授权 |

## 本项目的可迁移性

| 组件 | 是否依赖 Windows |
|---|---|
| 服务镜像与 compose | 否（换 Linux 直接 `docker compose up`） |
| Nginx/TLS | 否 |
| Postgres/Redis/Chroma | 否 |
| E 盘 loop 挂载数据盘 | **是**（WSL 特有，Linux 上用挂载点或 LVM） |
| 宿主侧 Python 脚本（smoke/load 等） | 是（可改用容器内运行） |

## 面试话术

> “应用层全部是 Linux 容器；本地开发宿主是 Windows + WSL2，生产会跑在 Linux 主机或托管 K8s。迁移只需要换宿主和存储挂载方式，compose 与镜像不动。”

## 如果要“真部署”一次

1. 租 Ubuntu 22.04（2C4G 起），装 Docker + compose 插件
2. 用宿主机目录替代 loop 镜像：`/var/lib/docker` 直接用系统盘或挂载数据盘
3. 代码复制后 `docker compose up -d`，`.env` 填真实密钥
4. 只开 80/443；Grafana/Jaeger/Prometheus 走 SSH 隧道
5. 关闭 `/admin/chaos`，改掉默认密码
