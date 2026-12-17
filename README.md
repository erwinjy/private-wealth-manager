# 私人财务管家｜源码归档

此仓库为「正式交付修复」源码树的独立快照，含 Python 后端、Alembic 迁移、Web 客户端和 Android 配套源码。Python 清单标为 1.0.0rc13，Web 为 1.0.0-rc34.14-delivery-repair；组件版本不同。本仓库不是生产部署，也不是后期验收安装包的源码等价声明。

## 隐私与部署

- 未归档真实财务数据、截图、数据库、密钥、日志、安装包、历史候选、虚拟机、验收资料、OCR 二进制或现网部署配置。
- 两处本机部署目标仅在此快照中替换成示例地址。未核原始图稿用中性占位文件维持引用；原项目不变。
- Web 依赖见 client/package.json 与 client/package-lock.json；Python 见 pyproject.toml、requirements.txt 和锁定清单；数据迁移见 alembic/。Android Gradle Wrapper 二进制未纳入。
- 本次只检查源码语法、文件范围和凭据模式，未连生产、构建安装包或重新做业务验收。
