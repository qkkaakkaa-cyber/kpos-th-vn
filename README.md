# KPOS 泰国与越南

这是 KPOS 的公开源码包，包含泰国中文社与越南中文社两个工作区。两个工作区共用后端和客户端，按 `KPOS_WORKSPACE` 切换。

| 工作区 | 配置值 | 本地示例端口 |
| --- | --- | --- |
| 泰国中文社 | `th` | `8501` |
| 越南中文社 | `vn` | `8502` |

## 本地运行

后端需要 Python 3.11 及以上和 FFmpeg。用独立的 `MPT_HOME` 保存各工作区的配置与作品。

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt

MPT_HOME="$PWD/local-th" KPOS_WORKSPACE=th streamlit run webui/server.py --server.address=127.0.0.1 --server.port=8501

# 在另一终端激活同一虚拟环境后启动越南版。
MPT_HOME="$PWD/local-vn" KPOS_WORKSPACE=vn streamlit run webui/server.py --server.address=127.0.0.1 --server.port=8502
```

首次启动以 `config.example.toml` 为模板生成配置。运行生成、采集和发布服务前，请在各自工作区配置自己的服务凭据及平台授权。生产账号、运行数据、签名文件和媒体素材随部署环境自备。

## 客户端源码

- `webui/kpos-web` 是网页工作台。在该目录运行 `npm ci` 和 `npm run build` 即可构建。
- `webui/kpos-desktop` 包含员工端和后台，可用同样的命令构建。开发时可用 `npm run dev:mock` 预览示例数据。
- `deployment/news-brain-20261111/ios` 包含 iOS 和 macOS 的 Xcode 项目。真机签名和第三方分享能力需填自己的应用配置。抖音和快手的官方 iOS SDK 可按各自官方文档接入，源码保留了相应的客户端桥接。

KPOS 基于 [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) 开发，并保留上游 MIT 许可证。随附开源字体的许可放在对应资源目录。
