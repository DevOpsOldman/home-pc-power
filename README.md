# 功能管理 1.2.0

Windows x64 桌面版，沿用原有启动图标。请在首页底部点「检查更新」，确认后重启。手动更新时先退出托盘程序，将安装文件解压到原程序目录，保留应用数据目录。直接运行 start_home_pc.vbs 可打开窗口。

- 首页整合工作站、本机服务和挂载设置，支持查看连接用途。
- 路由管理显示真实设备，按已管理和未管理分栏，支持设备类型、代理和 IPv4 选线。需要家庭局域网和可信路由登录。请勿在外网把陌生网关当作家庭路由器。选线仅适用于兼容的路由环境和新建直连 IPv4 连接，路由重载可能清除规则。
- HomeWG VPN 支持本机服务启停和握手状态。已配置的电脑无需重复安装。未安装时可选择启动 WireGuard 官方安装向导。更新不会自动安装驱动、导入隧道或连接 VPN。
- 需要 Python 3.11 至 3.13、Tk 和 pywin32。首次运行如缺少 pywin32，原启动器可能尝试在线安装。

## 本机设置

外网更新不需要先连接 VPN。升级不会导入其他电脑的账号、服务器地址、凭据和设备记录。原有程序数据目录为 %LOCALAPPDATA%\home-pc-power。请保留该目录。外网下家庭路由功能可能不可用。

家庭网关优先读取 router-profile.json、wan.json。专用环境可在本机数据目录的 site-settings.json 补充 router、ssh_alias、check_host、company、company_orca、workstation_ssh、workstation_orca、laptop_orca 等字段，端口请使用整数。缺少对应参数时部分 FRP 状态会显示未读取。请勿在该文件内保存密码或私钥。

## WireGuard for Windows 1.1.1 x64
https://download.wireguard.com/windows-client/wireguard-amd64-1.1.1.msi

Copyright (C) 2018-2026 WireGuard LLC. All Rights Reserved.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
