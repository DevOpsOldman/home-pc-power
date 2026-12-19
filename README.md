# 功能管理

Windows 托盘小工具：工作站开关机、远程桌面、反向隧道、共享盘挂载，以及公司电脑远程桌面入口。

## 安装

1. 安装 Python 3（建议装到用户目录的 `Programs\Python`）。
2. 把本仓库程序文件放到 `%LOCALAPPDATA%\Programs\home-pc-power\`。
3. 双击 `start_home_pc.vbs`。没有 pywin32 时会提示安装。

运行数据（主机、端口、用户、布局、出口线路、日志）写在 `%LOCALAPPDATA%\home-pc-power\`，**不要**放进仓库。出口线路选择在 `wan.json`，字段是 `choice`（`auto` / `telecom` / `unicom`）和 `router`（默认 `http://192.168.31.1/cgi-bin/wan-choice`）。只在能访问家里路由器 `192.168.31.1` 时，向局域网 GET/POST 该地址；POST JSON 为 `{"choice":"auto"}`、`{"choice":"telecom"}` 或 `{"choice":"unicom"}`。接口按请求来源的局域网地址改那一台电脑的出口。接口 404 或不通时仍保存本机选择，窗口提示「线路接口还没开通」。在家且接口可用时，窗口会显示当前公网 IPv4 和运营商；点选后先提示正在确认出口，等路由器状态跟上再刷新。软件不保存路由器密码。

## 更新

程序可从本仓库的 GitHub Release 检查更新。窗口底部可选择：

| 模式 | 行为 |
| --- | --- |
| 自动 | 启动后检查；有新版本则下载并重启 |
| 手动 | 只在点「检查更新」时检查 |
| 关闭 | 不检查 |

发布新版本时打 `v主.次.修订` 标签，并上传资源包 `home-pc-power.zip`（仅程序文件，不含本机配置）。

## 仓库文件

- `home_pc_power.py`：主程序
- `start_home_pc.vbs`：启动脚本
- `home-pc.ico`：图标
- `使用说明.md`：用法
- `VERSION`：当前版本号
