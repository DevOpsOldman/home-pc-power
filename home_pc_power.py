# -*- coding: utf-8 -*-
"""功能管理：家里工作站的开机、关机、远程桌面、反向隧道，以及微信多开自动保存。

每台电脑自己的配置和日志在本机 LocalAppData\\home-pc-power。Z:\\功能管理 是给其他电脑用的副本。
工作站写在 workstation.json。没有主机、端口、用户时，不显示开机和工作站远程桌面。
公司电脑远程桌面写在 company.json。主机、端口、用户都填了才显示，直接连公网地址，不经本机 SSH 转发。
点「打开远程桌面」或「重新检查」时，先 SSH 到 yellowcow，把公司远程的放行地址改成这次连接的来源地址。
笔记本隧道和共享盘写在 local.json；共享盘的主机、共享名等会同步到挂载脚本旁的 config.json。
配好后开机登录会自动挂上，界面会定时复查；掉线后自动重挂，避免显示正常但资源管理器没有盘符。
provider 为 frpc 时，这条反向隧道由本机 frpc 维持。窗口分开显示各条通断。
点「重新挂载」时，只拉起本机不正常的共享盘、主 FRP 和公司电脑 Orca FRP；已经正常的保持不动。
笔记本 Orca FRP 和工作站 FRP 在别的电脑上，本机重新挂载不能去那两台机器上拉进程。
各台电脑的 FRP 客户端通断分开显示，某一条掉线不会被其它仍接通的线路盖住。
微信多开自动保存读写 %APPDATA%\\WeChatMulti\\features.txt，托盘常驻时按间隔执行 --save-online。
版本号在 VERSION；更新偏好在 update.json（自动 / 手动 / 关闭），从 GitHub Release 拉取程序文件，不改本机配置。
出口线路写在 wan.json。只有同时满足才显示：当前在局域网、已经配置路由、并且有多项网线。不在局域网、没配置路由或只有一条网线时隐藏。不在局域网时不访问路由器。接口还没开通时只保存本机选择。开机后由功能管理拉起的本机程序写在 boot.json，目前可开关本机 Orca。开机启动和检查更新固定在窗口最下面。
桌面图标和开机任务都经 wscript 调 pythonw，不出现控制台。
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def _ensure_pywin32() -> None:
    try:
        import win32api  # noqa: F401
        import win32con  # noqa: F401
        import win32gui  # noqa: F401
        return
    except ImportError:
        pass
    if os.environ.get("HOME_PC_PYWIN32_SETUP") == "1":
        ctypes.windll.user32.MessageBoxW(
            0,
            "没有 pywin32，自动安装后仍无法加载。请在这台电脑执行：python -m pip install pywin32",
            "功能管理",
            0x30,
        )
        raise SystemExit(1)
    exe = Path(sys.executable)
    pip_exe = exe.with_name("python.exe")
    if not pip_exe.is_file():
        pip_exe = exe
    ctypes.windll.user32.MessageBoxW(0, "这台电脑还没有 pywin32，开始安装。安装时请稍等。", "功能管理", 0x40)
    result = subprocess.run(
        [str(pip_exe), "-m", "pip", "install", "--user", "--disable-pip-version-check", "pywin32"],
        capture_output=True,
    )
    if result.returncode != 0:
        ctypes.windll.user32.MessageBoxW(
            0,
            "pywin32 没有装上。请打开命令行执行：python -m pip install pywin32",
            "功能管理",
            0x30,
        )
        raise SystemExit(1)
    os.environ["HOME_PC_PYWIN32_SETUP"] = "1"
    os.execv(sys.executable, [sys.executable, *sys.argv])


_ensure_pywin32()
import win32api
import win32con
import win32gui

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "home-pc-power"
TOOL_DIR = Path(r"Z:\功能管理")
LOG_PATH = DATA_DIR / "logs" / "home-pc.log"
STATE_PATH = DATA_DIR / "state.json"
ICON_PATH = APP_DIR / "home-pc.ico"
SHOW_FLAG = DATA_DIR / "show.request"
TITLE = "功能管理"
MUTEX_NAME = "Local\\HomePcPower.SingleInstance"
WORKSTATION_PATH = DATA_DIR / "workstation.json"
COMPANY_PATH = DATA_DIR / "company.json"
LOCAL_PATH = DATA_DIR / "local.json"
BOOTSTRAP_PATH = DATA_DIR / "share-boot.ini"
DEFAULT_TOOL_DIR = Path(r"Z:\功能管理")
LAYOUT_PATH = DATA_DIR / "layout.json"
LAUNCHER_PATH = DATA_DIR / "start_home_pc.vbs"
VERSION_PATH = APP_DIR / "VERSION"
UPDATE_PATH = DATA_DIR / "update.json"
WAN_PATH = DATA_DIR / "wan.json"
BOOT_APPS_PATH = DATA_DIR / "boot.json"
ORCA_EXE_PATH = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "orca" / "Orca.exe"
WAN_HOME_HOST = "192.168.31.1"
WAN_DEFAULT_ROUTER = "http://192.168.31.1/cgi-bin/wan-choice"
WAN_PROBE_TIMEOUT = 0.8
WAN_HTTP_TIMEOUT = 1.0
WAN_CHOICES = ("auto", "telecom", "unicom")
WAN_LINE_CHOICES = ("telecom", "unicom")
WAN_CHOICE_LABELS = {
    "auto": "默认：电信优先，联通备用",
    "telecom": "电信",
    "unicom": "联通",
}
GITHUB_REPO = "DevOpsOldman/home-pc-power"
UPDATE_ASSET = "home-pc-power.zip"
UPDATE_FILES = (
    "home_pc_power.py",
    "start_home_pc.vbs",
    "使用说明.md",
    "home-pc.ico",
    "VERSION",
    "README.md",
)
UPDATE_MODES = ("auto", "manual", "off")
UPDATE_MODE_LABELS = {
    "auto": "自动",
    "manual": "手动",
    "off": "关闭",
}
SECTION_LABELS = {
    "workstation": "工作站开关机",
    "local": "这台笔记本",
    "wan": "出口线路",
    "company": "公司电脑远程桌面",
    "wechat": "微信多开",
    "forward": "工作站远程桌面",
    "tunnel": "工作站隧道",
    "boot": "开机启动",
}
DEFAULT_SECTION_ORDER = (
    "workstation",
    "local",
    "wan",
    "company",
    "wechat",
    "forward",
    "tunnel",
    "boot",
)
TWO_COLUMN_WIDTH = 980
DEFAULT_WINDOW_WIDTH = 600
DEFAULT_WINDOW_HEIGHT = 720
MIN_WINDOW_WIDTH = 560
MIN_WINDOW_HEIGHT = 480
VAULT_DIR = Path(os.environ["LOCALAPPDATA"]) / "VeraCryptPortable"
VAULT_OPEN_PS1 = VAULT_DIR / "打开密盘.ps1"
VAULT_CLOSE_PS1 = VAULT_DIR / "关闭密盘.ps1"
VAULT_CREATE_PS1 = VAULT_DIR / "创建密盘.ps1"
VAULT_REQUEST = VAULT_DIR / "create-request.json"
VAULT_RESULT = VAULT_DIR / "create-result.json"

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200
NAS_CANDIDATES = (
    ("nas-lan", 3),
    ("nas", 6),
    ("nas-frp", 10),
)


@dataclass(frozen=True)
class Workstation:
    name: str = "工作站"
    pc_name: str = ""
    host: str = ""
    port: int = 0
    user: str = ""
    ssh_host: str = "yellowcow"
    rdp_port: int = 13389
    rdp_remote: int = 23389
    reverse_port: int = 22423
    power_command: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.host and self.user and self.port > 0)

    @property
    def tunnel_command(self) -> str:
        return f"ssh -p {self.port} {self.user}@{self.host}"

    @property
    def rdp_mark(self) -> str:
        return f"127.0.0.1:{self.rdp_port}:127.0.0.1:{self.rdp_remote}"

    @property
    def reverse_spec(self) -> str:
        return f"{self.reverse_port}:127.0.0.1:22"

    @property
    def heading(self) -> str:
        if self.pc_name:
            return f"{self.name} · {self.pc_name}"
        return self.name


_WS = Workstation()
_WS_LOCK = threading.Lock()


def workstation() -> Workstation:
    with _WS_LOCK:
        return _WS


def set_workstation(ws: Workstation) -> None:
    global _WS
    with _WS_LOCK:
        _WS = ws


def _as_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_workstation() -> Workstation:
    try:
        data = json.loads(WORKSTATION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    ws = Workstation(
        name=str(data.get("name") or "工作站").strip() or "工作站",
        pc_name=str(data.get("pc_name") or "").strip(),
        host=str(data.get("host") or "").strip(),
        port=_as_int(data.get("port"), 0),
        user=str(data.get("user") or "").strip(),
        ssh_host=str(data.get("ssh_host") or "yellowcow").strip() or "yellowcow",
        rdp_port=_as_int(data.get("rdp_port"), 13389),
        rdp_remote=_as_int(data.get("rdp_remote"), 23389),
        reverse_port=_as_int(data.get("reverse_port"), 22423),
        power_command=str(data.get("power_command") or "").strip(),
    )
    set_workstation(ws)
    return ws


def save_workstation(ws: Workstation) -> None:
    set_workstation(ws)
    if not ws.enabled:
        WORKSTATION_PATH.unlink(missing_ok=True)
        return
    payload = {
        "name": ws.name,
        "pc_name": ws.pc_name,
        "host": ws.host,
        "port": ws.port,
        "user": ws.user,
        "ssh_host": ws.ssh_host,
        "rdp_port": ws.rdp_port,
        "rdp_remote": ws.rdp_remote,
        "reverse_port": ws.reverse_port,
        "power_command": ws.power_command,
    }
    WORKSTATION_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class CompanyDesktop:
    name: str = "公司电脑"
    pc_name: str = ""
    host: str = ""
    rdp_port: int = 13389
    user: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.host and self.user and self.rdp_port > 0)

    @property
    def target(self) -> str:
        return f"{self.host}:{self.rdp_port}"

    @property
    def heading(self) -> str:
        if self.pc_name:
            return f"{self.name} · {self.pc_name}"
        return self.name


_COMPANY = CompanyDesktop()
_COMPANY_LOCK = threading.Lock()


def company_desktop() -> CompanyDesktop:
    with _COMPANY_LOCK:
        return _COMPANY


def set_company_desktop(desktop: CompanyDesktop) -> None:
    global _COMPANY
    with _COMPANY_LOCK:
        _COMPANY = desktop


def load_company_desktop() -> CompanyDesktop:
    try:
        data = json.loads(COMPANY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    desktop = CompanyDesktop(
        name=str(data.get("name") or "公司电脑").strip() or "公司电脑",
        pc_name=str(data.get("pc_name") or "").strip(),
        host=str(data.get("host") or "").strip(),
        rdp_port=_as_int(data.get("rdp_port"), 13389),
        user=str(data.get("user") or "").strip(),
    )
    set_company_desktop(desktop)
    return desktop


def save_company_desktop(desktop: CompanyDesktop) -> None:
    set_company_desktop(desktop)
    if not desktop.enabled:
        COMPANY_PATH.unlink(missing_ok=True)
        return
    payload = {
        "name": desktop.name,
        "pc_name": desktop.pc_name,
        "host": desktop.host,
        "rdp_port": desktop.rdp_port,
        "user": desktop.user,
    }
    COMPANY_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


_LAYOUT_ORDER = list(DEFAULT_SECTION_ORDER)
_WINDOW_SIZE = (DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
_LAYOUT_LOCK = threading.Lock()


def section_order() -> list[str]:
    with _LAYOUT_LOCK:
        return list(_LAYOUT_ORDER)


def window_size() -> tuple[int, int]:
    with _LAYOUT_LOCK:
        return _WINDOW_SIZE


def set_section_order(order: list[str]) -> None:
    global _LAYOUT_ORDER
    cleaned: list[str] = []
    for key in order:
        if key in SECTION_LABELS and key not in cleaned:
            cleaned.append(key)
    for key in DEFAULT_SECTION_ORDER:
        if key not in cleaned:
            cleaned.append(key)
    with _LAYOUT_LOCK:
        _LAYOUT_ORDER = cleaned


def set_window_size(width: int, height: int) -> None:
    global _WINDOW_SIZE
    width = max(MIN_WINDOW_WIDTH, min(4000, int(width)))
    height = max(MIN_WINDOW_HEIGHT, min(3000, int(height)))
    with _LAYOUT_LOCK:
        _WINDOW_SIZE = (width, height)


def _read_layout_file() -> dict:
    try:
        data = json.loads(LAYOUT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_layout_file() -> None:
    payload = {
        "order": section_order(),
        "window": {"width": window_size()[0], "height": window_size()[1]},
    }
    LAYOUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_section_order() -> list[str]:
    data = _read_layout_file()
    raw = data.get("order")
    order = [str(item).strip() for item in raw] if isinstance(raw, list) else []
    set_section_order(order)
    raw_window = data.get("window")
    if isinstance(raw_window, dict):
        set_window_size(
            _as_int(raw_window.get("width"), DEFAULT_WINDOW_WIDTH),
            _as_int(raw_window.get("height"), DEFAULT_WINDOW_HEIGHT),
        )
    return section_order()


def save_section_order(order: list[str]) -> None:
    set_section_order(order)
    _write_layout_file()


def save_window_size(width: int, height: int) -> None:
    set_window_size(width, height)
    _write_layout_file()


@dataclass(frozen=True)
class TunnelLink:
    ssh_host: str = ""
    reverse_port: int = 0
    check_host: str = ""
    provider: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.ssh_host and self.reverse_port > 0 and self.check_host)

    @property
    def kind_label(self) -> str:
        return "frpc" if self.provider == "frpc" else "SSH"

    @property
    def row_title(self) -> str:
        return "反向隧道"

    @property
    def reverse_spec(self) -> str:
        return f"{self.reverse_port}:127.0.0.1:22"


@dataclass(frozen=True)
class ShareLink:
    key: str
    title: str
    letter: str
    script: str
    lan_host: str = ""
    lan_share: str = ""
    lan_user: str = "admin"
    rclone_remote: str = ""
    volume_name: str = ""
    marker_name: str = ""
    app_folder: str = "功能管理"
    offline_text: str = ""
    remote_prefix: str = ""
    wan_match: str = ""

    @property
    def resolved_prefix(self) -> str:
        if self.remote_prefix:
            prefix = self.remote_prefix.replace("/", "\\")
            if not prefix.endswith("\\"):
                prefix += "\\"
            return prefix
        if self.lan_host:
            return f"\\\\{self.lan_host}\\"
        return ""

    @property
    def lan_unc(self) -> str:
        if self.lan_host and self.lan_share:
            return f"\\\\{self.lan_host}\\{self.lan_share}"
        return ""

    @property
    def resolved_wan_match(self) -> str:
        if self.wan_match:
            return self.wan_match
        remote = (self.rclone_remote or "").replace("\\", "/").rstrip("/")
        if remote:
            part = remote.split("/")[-1]
            if ":" in part:
                part = part.split(":")[-1]
            if part:
                return part
        return self.lan_share

    @property
    def app_dir(self) -> str:
        folder = (self.app_folder or "功能管理").strip().strip("\\/")
        if self.letter and folder:
            return f"{self.letter}\\{folder}"
        return ""


@dataclass(frozen=True)
class RdpLink:
    key: str
    title: str
    host: str
    port: int = 3389
    user: str = ""

    @property
    def target(self) -> str:
        if self.port in (0, 3389):
            return self.host
        return f"{self.host}:{self.port}"


@dataclass(frozen=True)
class LocalLinks:
    tunnel: TunnelLink = TunnelLink()
    shares: tuple[ShareLink, ...] = ()
    rdps: tuple[RdpLink, ...] = ()

    @property
    def attached(self) -> bool:
        return self.tunnel.enabled or bool(self.shares) or bool(self.rdps)


_LOCAL_LINKS = LocalLinks()
_LOCAL_LINKS_LOCK = threading.Lock()


def local_links() -> LocalLinks:
    with _LOCAL_LINKS_LOCK:
        return _LOCAL_LINKS


def set_local_links(links: LocalLinks) -> None:
    global _LOCAL_LINKS
    with _LOCAL_LINKS_LOCK:
        _LOCAL_LINKS = links


def _normalize_letter(text: str) -> str:
    text = text.strip().upper().rstrip("\\")
    if len(text) == 1 and text.isalpha():
        return f"{text}:"
    if len(text) == 2 and text[0].isalpha() and text[1] == ":":
        return text
    return ""



def _parse_host_from_prefix(prefix: str) -> str:
    text = prefix.strip().replace("/", "\\").strip("\\")
    if not text:
        return ""
    return text.split("\\", 1)[0]


def _share_from_dict(item: dict) -> ShareLink | None:
    letter = _normalize_letter(str(item.get("letter") or ""))
    script = str(item.get("script") or "").strip()
    title = str(item.get("title") or "").strip()
    key = str(item.get("key") or "").strip().lower()
    if not key and letter:
        key = letter[0].lower()
    if not (key and letter and script and title):
        return None
    remote_prefix = str(item.get("remote_prefix") or "").strip()
    lan_host = str(item.get("lan_host") or "").strip()
    lan_share = str(item.get("lan_share") or "").strip()
    if not lan_host and remote_prefix:
        lan_host = _parse_host_from_prefix(remote_prefix)
    if not lan_share:
        lan_share = title
    rclone_remote = str(item.get("rclone_remote") or "").strip()
    wan_match = str(item.get("wan_match") or "").strip()
    volume_name = str(item.get("volume_name") or "").strip() or lan_share or title
    marker_name = str(item.get("marker_name") or "").strip() or (f"{volume_name}映射说明.txt" if volume_name else "")
    app_folder = str(item.get("app_folder") or "").strip() or "功能管理"
    lan_user = str(item.get("lan_user") or "").strip() or "admin"
    if not remote_prefix and lan_host:
        remote_prefix = f"\\\\{lan_host}\\"
    if not wan_match and rclone_remote:
        part = rclone_remote.replace("\\", "/").rstrip("/").split("/")[-1]
        if ":" in part:
            part = part.split(":")[-1]
        wan_match = part
    return ShareLink(
        key=key,
        title=title,
        letter=letter,
        script=script,
        lan_host=lan_host,
        lan_share=lan_share,
        lan_user=lan_user,
        rclone_remote=rclone_remote,
        volume_name=volume_name,
        marker_name=marker_name,
        app_folder=app_folder,
        offline_text=str(item.get("offline_text") or "").strip(),
        remote_prefix=remote_prefix,
        wan_match=wan_match,
    )


def share_to_dict(share: ShareLink) -> dict:
    return {
        "key": share.key,
        "title": share.title,
        "letter": share.letter,
        "script": share.script,
        "lan_host": share.lan_host,
        "lan_share": share.lan_share,
        "lan_user": share.lan_user,
        "rclone_remote": share.rclone_remote,
        "volume_name": share.volume_name,
        "marker_name": share.marker_name,
        "app_folder": share.app_folder,
        "remote_prefix": share.resolved_prefix,
        "wan_match": share.resolved_wan_match,
        "offline_text": share.offline_text,
    }


def write_share_mount_config(share: ShareLink) -> None:
    if not share.script:
        return
    folder = Path(share.script).expanduser().resolve().parent
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "letter": share.letter,
        "lan_host": share.lan_host,
        "lan_share": share.lan_share,
        "lan_user": share.lan_user or "admin",
        "volume_name": share.volume_name or share.lan_share or share.title,
        "marker_name": share.marker_name
        or f"{share.volume_name or share.lan_share or share.title}映射说明.txt",
        "rclone_remote": share.rclone_remote,
        "app_folder": share.app_folder or "功能管理",
    }
    (folder / "config.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_share_bootstrap(links: LocalLinks | None = None) -> None:
    links = links or local_links()
    share = next((item for item in links.shares if item.lan_unc), None)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if share is None:
        BOOTSTRAP_PATH.unlink(missing_ok=True)
        return
    lines = [
        f"letter={share.letter}",
        f"unc={share.lan_unc}",
        f"user={share.lan_user or 'admin'}",
        f"app_folder={share.app_folder or '功能管理'}",
        f"app_dir={share.app_dir}",
    ]
    BOOTSTRAP_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def tool_dir() -> Path:
    for share in local_links().shares:
        if share.app_dir:
            return Path(share.app_dir)
    try:
        text = BOOTSTRAP_PATH.read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        if line.startswith("app_dir=") and line.split("=", 1)[1].strip():
            return Path(line.split("=", 1)[1].strip())
    return DEFAULT_TOOL_DIR


def load_local_links() -> LocalLinks:
    try:
        data = json.loads(LOCAL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw_tunnel = data.get("tunnel") if isinstance(data.get("tunnel"), dict) else {}
    tunnel = TunnelLink(
        ssh_host=str(raw_tunnel.get("ssh_host") or "").strip(),
        reverse_port=_as_int(raw_tunnel.get("reverse_port"), 0),
        check_host=str(raw_tunnel.get("check_host") or "").strip(),
        provider=str(raw_tunnel.get("provider") or "").strip(),
    )
    shares: list[ShareLink] = []
    raw_shares = data.get("shares")
    if isinstance(raw_shares, list):
        for item in raw_shares:
            if not isinstance(item, dict):
                continue
            share = _share_from_dict(item)
            if share is not None:
                shares.append(share)
    rdps: list[RdpLink] = []
    raw_rdps = data.get("rdps")
    if isinstance(raw_rdps, list):
        used = {share.key for share in shares}
        for item in raw_rdps:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            host = str(item.get("host") or "").strip()
            port = _as_int(item.get("port"), 3389)
            user = str(item.get("user") or "").strip()
            key = str(item.get("key") or "").strip().lower()
            if not title or not host or not 1 <= port <= 65535:
                continue
            if not key:
                key = _make_rdp_key(host, used)
            if key in used:
                continue
            used.add(key)
            rdps.append(RdpLink(key=key, title=title, host=host, port=port, user=user))
    links = LocalLinks(tunnel=tunnel, shares=tuple(shares), rdps=tuple(rdps))
    set_local_links(links)
    return links


def _make_rdp_key(host: str, used: set[str]) -> str:
    base = "".join(ch if ch.isalnum() else "_" for ch in host.lower()).strip("_") or "host"
    key = f"rdp_{base}"
    n = 2
    while key in used:
        key = f"rdp_{base}_{n}"
        n += 1
    return key


def save_local_links(links: LocalLinks) -> None:
    set_local_links(links)
    if not links.attached:
        LOCAL_PATH.unlink(missing_ok=True)
        BOOTSTRAP_PATH.unlink(missing_ok=True)
        return
    payload = {
        "tunnel": {
            "ssh_host": links.tunnel.ssh_host,
            "reverse_port": links.tunnel.reverse_port,
            "check_host": links.tunnel.check_host,
            **({"provider": links.tunnel.provider} if links.tunnel.provider else {}),
        }
        if links.tunnel.enabled
        else {},
        "shares": [share_to_dict(share) for share in links.shares],
        "rdps": [
            {
                "key": rdp.key,
                "title": rdp.title,
                "host": rdp.host,
                "port": rdp.port,
                "user": rdp.user,
            }
            for rdp in links.rdps
        ],
    }
    LOCAL_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


BG = "#f3f5f8"
CARD = "#ffffff"
LINE = "#e4e9f0"
TEXT = "#1b2430"
MUTED = "#5d6b7c"
ON = "#157a3c"
OFF = "#6b7280"
BUSY = "#b45309"
BAD = "#b42318"
BLUE = "#1d4ed8"
BLUE_ACTIVE = "#1e40af"
RED = "#b91c1c"
RED_ACTIVE = "#991b1b"
GHOST = "#eef2f6"

WECHAT_MULTI_DIR = Path(os.environ.get("APPDATA", "")) / "WeChatMulti"
WECHAT_FEATURES_PATH = WECHAT_MULTI_DIR / "features.txt"
WECHAT_SAVE_LAST_PATH = WECHAT_MULTI_DIR / "online-save-last.txt"
WECHAT_MULTI_EXE_CANDIDATES = (
    Path(r"D:\Cursor\wechat\wechat-multi\bin\微信多开.exe"),
    Path(r"D:\Cursor\wechat\wechat-multi\bin\微信多开-已改.exe"),
)


def default_wechat_save_script() -> str:
    for path in WECHAT_MULTI_EXE_CANDIDATES:
        if path.is_file():
            return f'"{path}" --save-online'
    return '"微信多开.exe" --save-online'


def load_wechat_features() -> dict[str, str]:
    data = {
        "online_save_enabled": "1",
        "online_save_interval_minutes": "5",
        "online_save_script": default_wechat_save_script(),
    }
    if not WECHAT_FEATURES_PATH.is_file():
        return data
    try:
        for raw in WECHAT_FEATURES_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
    except OSError:
        pass
    if not data.get("online_save_script"):
        data["online_save_script"] = default_wechat_save_script()
    return data


def save_wechat_features(data: dict[str, str]) -> None:
    WECHAT_MULTI_DIR.mkdir(parents=True, exist_ok=True)
    enabled = "1" if str(data.get("online_save_enabled", "1")).strip() in {"1", "true", "True"} else "0"
    try:
        minutes = max(1, min(120, int(str(data.get("online_save_interval_minutes", "5")).strip() or "5")))
    except ValueError:
        minutes = 5
    script = str(data.get("online_save_script") or "").strip() or default_wechat_save_script()
    text = (
        "# 微信多开 · 功能管理\n"
        f"online_save_enabled={enabled}\n"
        f"online_save_interval_minutes={minutes}\n"
        f"online_save_script={script}\n"
    )
    WECHAT_FEATURES_PATH.write_text(text, encoding="utf-8")


def wechat_save_enabled(data: dict[str, str] | None = None) -> bool:
    data = data or load_wechat_features()
    value = str(data.get("online_save_enabled", "1")).strip()
    return value in {"1", "true", "True"}


def wechat_save_interval_minutes(data: dict[str, str] | None = None) -> int:
    data = data or load_wechat_features()
    try:
        minutes = int(str(data.get("online_save_interval_minutes", "5")).strip() or "5")
    except ValueError:
        minutes = 5
    return max(1, min(120, minutes))


def wechat_last_save_summary() -> str:
    if not WECHAT_SAVE_LAST_PATH.is_file():
        return "尚未执行过在线保存"
    try:
        lines = [line.strip() for line in WECHAT_SAVE_LAST_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return "尚未执行过在线保存"
    if not lines:
        return "尚未执行过在线保存"
    when = lines[0]
    if len(lines) >= 2 and lines[1] == "no-change":
        return f"上次 {when}（无变化）"
    names = [line for line in lines[1:] if line]
    if not names:
        return f"上次 {when}"
    return f"上次 {when} → {'、'.join(names)}"


def weixin_running() -> bool:
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
        )
    except OSError:
        return False
    out = (result.stdout or "").lower()
    return "weixin.exe" in out


def _decode_command_output(data: bytes) -> str:
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _wechat_failure_text(detail: str) -> str:
    text = " ".join(detail.split())
    if "不是内部或外部命令" in text or "not recognized" in text.lower() or "找不到" in text:
        return "找不到微信多开程序，请点浏览重新选择"
    if not text or "\ufffd" in text:
        return "自动保存没有成功"
    return text[:80]


def run_wechat_online_save(script: str | None = None) -> tuple[bool, str]:
    command = (script or load_wechat_features().get("online_save_script") or default_wechat_save_script()).strip()
    if not command:
        return False, "未配置执行脚本"
    try:
        completed = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            timeout=60,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return False, "执行超时"
    except OSError as exc:
        return False, str(exc)
    detail = _decode_command_output((completed.stdout or b"") + (completed.stderr or b"")).strip()
    if completed.returncode != 0:
        return False, _wechat_failure_text(detail)
    return True, detail or wechat_last_save_summary()


def log(message: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message.replace(chr(0), '')}\n")


def write_icon(path: Path) -> None:
    def pixels(size: int) -> bytes:
        raw = bytearray()
        center = (size - 1) / 2
        radius = size * 0.46
        for y in range(size - 1, -1, -1):
            for x in range(size):
                dx = (x - center) / radius
                dy = (center - y) / radius
                dist = (dx * dx + dy * dy) ** 0.5
                ring = 0.46 <= dist <= 0.78 and not (abs(dx) < 0.18 and dy > 0.18)
                stem = abs(dx) < 0.13 and -0.02 <= dy <= 0.92
                if ring or stem:
                    raw.extend((255, 255, 255, 255))
                elif dist <= 1:
                    raw.extend((216, 78, 29, 255))  # BGRA of #1d4ed8
                else:
                    raw.extend((0, 0, 0, 0))
        return bytes(raw)

    def image(size: int) -> bytes:
        header = struct_bmp(size)
        xor_bitmap = pixels(size)
        mask_row = ((size + 31) // 32) * 4
        return header + xor_bitmap + (b"\x00" * mask_row * size)

    images = [image(size) for size in (16, 32, 48, 64)]
    blob = bytearray()
    blob += (0).to_bytes(2, "little")
    blob += (1).to_bytes(2, "little")
    blob += len(images).to_bytes(2, "little")
    offset = 6 + 16 * len(images)
    for size, data in zip((16, 32, 48, 64), images):
        blob.append(size if size < 256 else 0)
        blob.append(size if size < 256 else 0)
        blob.append(0)
        blob.append(0)
        blob += (1).to_bytes(2, "little")
        blob += (32).to_bytes(2, "little")
        blob += len(data).to_bytes(4, "little")
        blob += offset.to_bytes(4, "little")
        offset += len(data)
    for data in images:
        blob += data
    path.write_bytes(blob)


def struct_bmp(size: int) -> bytes:
    import struct

    return struct.pack(
        "<IiiHHIIiiII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        size * size * 4,
        0,
        0,
        0,
        0,
    )


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def app_version() -> str:
    try:
        text = VERSION_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
    return text or "0.0.0"


def _version_tuple(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in re.split(r"[^\d]+", text.strip().lstrip("vV")):
        if not piece:
            continue
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts or [0])


def version_newer(remote: str, local: str) -> bool:
    return _version_tuple(remote) > _version_tuple(local)


def load_update_settings() -> dict[str, str]:
    try:
        data = json.loads(UPDATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    mode = str(data.get("mode") or "manual").strip().lower()
    if mode not in UPDATE_MODES:
        mode = "manual"
    return {
        "mode": mode,
        "repo": str(data.get("repo") or GITHUB_REPO).strip() or GITHUB_REPO,
        "skipped": str(data.get("skipped") or "").strip(),
        "last_check": str(data.get("last_check") or "").strip(),
        "last_result": str(data.get("last_result") or "").strip(),
    }


def save_update_settings(settings: dict[str, str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "mode": settings.get("mode") or "manual",
        "repo": settings.get("repo") or GITHUB_REPO,
        "skipped": settings.get("skipped") or "",
        "last_check": settings.get("last_check") or "",
        "last_result": settings.get("last_result") or "",
    }
    UPDATE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _normalize_wan_choice(value: object) -> str:
    choice = str(value or "auto").strip().lower()
    return choice if choice in WAN_CHOICES else "auto"


def _is_private_ipv4(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.version != 4:
        return False
    return (
        addr in ipaddress.ip_network("10.0.0.0/8")
        or addr in ipaddress.ip_network("172.16.0.0/12")
        or addr in ipaddress.ip_network("192.168.0.0/16")
    )


def wan_router_url(raw: str | None = None) -> str | None:
    text = (raw if raw is not None else WAN_DEFAULT_ROUTER).strip() or WAN_DEFAULT_ROUTER
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    host = parsed.hostname or ""
    if not _is_private_ipv4(host):
        return None
    return urllib.parse.urlunparse(
        (parsed.scheme, parsed.netloc.split("@")[-1], parsed.path or "/", parsed.params, parsed.query, "")
    )


def _read_wan_file() -> dict:
    try:
        data = json.loads(WAN_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def wan_configured() -> bool:
    return WAN_PATH.is_file()


def wan_lines(data: dict | None = None) -> tuple[str, ...]:
    payload = _read_wan_file() if data is None else data
    raw_lines = payload.get("lines")
    if isinstance(raw_lines, list):
        lines: list[str] = []
        for item in raw_lines:
            name = str(item or "").strip().lower()
            if name in WAN_LINE_CHOICES and name not in lines:
                lines.append(name)
        return tuple(lines)
    if wan_configured():
        return WAN_LINE_CHOICES
    return ()


def wan_router_configured(data: dict | None = None) -> bool:
    if not wan_configured() and data is None:
        return False
    payload = _read_wan_file() if data is None else data
    raw = str(payload.get("router") or "").strip()
    if not raw:
        return False
    return wan_router_url(raw) is not None


def load_wan_settings() -> dict[str, str]:
    data = _read_wan_file()
    router = wan_router_url(str(data.get("router") or WAN_DEFAULT_ROUTER)) or WAN_DEFAULT_ROUTER
    return {
        "choice": _normalize_wan_choice(data.get("choice")),
        "router": router,
    }


def save_wan_settings(settings: dict[str, str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current = load_wan_settings()
    existing = _read_wan_file()
    payload = {
        "choice": _normalize_wan_choice(settings.get("choice", current["choice"])),
        "router": wan_router_url(str(settings.get("router") or current["router"])) or WAN_DEFAULT_ROUTER,
    }
    if isinstance(existing.get("lines"), list):
        payload["lines"] = list(wan_lines(existing))
    WAN_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def at_home_lan(timeout: float = WAN_PROBE_TIMEOUT) -> bool:
    return port_open(80, WAN_HOME_HOST, timeout)


def wan_should_show(timeout: float = WAN_PROBE_TIMEOUT) -> bool:
    if not at_home_lan(timeout):
        return False
    if not wan_configured() or not wan_router_configured():
        return False
    return len(wan_lines()) >= 2


def _read_boot_apps() -> dict:
    try:
        data = json.loads(BOOT_APPS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_boot_apps() -> dict[str, bool]:
    data = _read_boot_apps()
    return {"orca": bool(data.get("orca"))}


def save_boot_apps(settings: dict[str, bool]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current = load_boot_apps()
    payload = {
        "orca": bool(settings.get("orca", current["orca"])),
    }
    BOOT_APPS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def orca_exe_path() -> Path | None:
    if ORCA_EXE_PATH.is_file():
        return ORCA_EXE_PATH
    shortcut = Path(os.environ["USERPROFILE"]) / "Desktop" / "Orca.lnk"
    if not shortcut.is_file():
        shortcut = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Orca.lnk"
    if not shortcut.is_file():
        return None
    code, out, _err = _powershell(
        "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'; "
        f"$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut('{_ps_literal(str(shortcut))}'); "
        "$lnk.TargetPath"
    )
    target = out.splitlines()[-1].strip() if code == 0 and out else ""
    path = Path(target) if target else None
    return path if path is not None and path.is_file() else None


def _orca_process_rows() -> list[tuple[int, str, str]]:
    text = _decode_bytes(
        _run_hidden(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                (
                    "Get-CimInstance Win32_Process -Filter \"Name = 'Orca.exe'\" | "
                    "ForEach-Object { '{0}{1}{2}{1}{3}' -f $_.ProcessId, [char]9, $_.ExecutablePath, $_.CommandLine }"
                ),
            ],
            timeout=20,
        ).stdout
        or b""
    )
    found: list[tuple[int, str, str]] = []
    for line in text.splitlines():
        pid_text, _, rest = line.partition("\t")
        exe, _, command = rest.partition("\t")
        if pid_text.strip().isdigit():
            found.append((int(pid_text.strip()), exe.strip(), command.strip()))
    return found


def _orca_main_process(path: str, command: str) -> bool:
    low_path = path.replace("/", "\\").lower()
    low_cmd = command.lower()
    if not low_path.endswith("\\programs\\orca\\orca.exe"):
        return False
    if "--type=" in low_cmd or ".js" in low_cmd or "daemon-entry" in low_cmd:
        return False
    return True


def orca_running() -> bool:
    for _pid, path, command in _orca_process_rows():
        if _orca_main_process(path, command):
            return True
    return False


def ensure_boot_apps() -> dict[str, str]:
    settings = load_boot_apps()
    result = {"orca": "off"}
    if not settings.get("orca"):
        return result
    if orca_running():
        log("本机 Orca 已在运行，没有再拉起")
        result["orca"] = "running"
        return result
    exe = orca_exe_path()
    if exe is None:
        log("找不到本机 Orca，没有拉起")
        result["orca"] = "missing"
        return result
    subprocess.Popen([str(exe)], cwd=str(exe.parent))
    log(f"已按本机正常方式拉起 Orca {exe}")
    result["orca"] = "started"
    return result


class _WanNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)


def _wan_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _WanNoRedirect())


def _wan_parse_body(raw: bytes) -> dict:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def request_wan_router(method: str, choice: str | None = None, router: str | None = None) -> dict:
    if not at_home_lan():
        return {"ok": False, "error": "只能在家使用", "at_home": False}
    if not wan_should_show():
        return {"ok": False, "error": "出口线路未启用", "at_home": True}
    url = wan_router_url(router if router is not None else load_wan_settings()["router"])
    if not url:
        return {"ok": False, "error": "线路接口还没开通", "at_home": True}
    headers = {
        "Accept": "application/json",
        "User-Agent": "home-pc-power",
    }
    data = None
    if method == "POST":
        headers["Content-Type"] = "application/json"
        data = json.dumps({"choice": _normalize_wan_choice(choice)}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _wan_opener().open(req, timeout=WAN_HTTP_TIMEOUT) as resp:
            payload = _wan_parse_body(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            payload = _wan_parse_body(exc.read() or b"")
        except Exception:
            payload = {}
        payload.setdefault("ok", False)
        payload.setdefault("error", "线路接口还没开通")
        payload["at_home"] = True
        return payload
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "error": "线路接口还没开通", "at_home": True}
    payload["at_home"] = True
    if payload.get("ok") is True:
        if "choice" in payload:
            payload["choice"] = _normalize_wan_choice(payload.get("choice"))
        return payload
    payload["ok"] = False
    payload.setdefault("error", "线路接口还没开通")
    return payload


def _gh_exe() -> str | None:
    found = shutil.which("gh")
    return found


def _run_gh(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    exe = _gh_exe()
    if not exe:
        raise RuntimeError("本机没有 GitHub CLI（gh），私有仓库更新需要先安装并登录")
    return subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def _github_api_json(url: str, token: str | None = None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "home-pc-power",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_latest_release(repo: str | None = None) -> dict[str, str]:
    repo = (repo or GITHUB_REPO).strip() or GITHUB_REPO
    token = (os.environ.get("HOME_PC_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip() or None
    data: dict | None = None
    if _gh_exe():
        result = _run_gh(["api", f"repos/{repo}/releases/latest"], timeout=45)
        if result.returncode == 0 and (result.stdout or "").strip():
            data = json.loads(result.stdout)
        else:
            detail = ((result.stderr or "") + "\n" + (result.stdout or "")).strip()
            if "Not Found" in detail or "404" in detail:
                raise RuntimeError("GitHub 上还没有 Release，先发布一个版本")
            if not token:
                raise RuntimeError(detail or "读取 GitHub Release 失败")
    if data is None:
        try:
            data = _github_api_json(f"https://api.github.com/repos/{repo}/releases/latest", token)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError("GitHub 上还没有 Release，或仓库不可访问") from exc
            raise RuntimeError(f"读取 GitHub Release 失败：HTTP {exc.code}") from exc
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise RuntimeError("Release 没有标签")
    version = tag.lstrip("vV")
    asset_url = ""
    asset_api = ""
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        if str(asset.get("name") or "") == UPDATE_ASSET:
            asset_url = str(asset.get("browser_download_url") or "")
            asset_api = str(asset.get("url") or "")
            break
    if not asset_url and not asset_api:
        raise RuntimeError(f"Release {tag} 缺少资源 {UPDATE_ASSET}")
    return {
        "tag": tag,
        "version": version,
        "name": str(data.get("name") or tag),
        "body": str(data.get("body") or ""),
        "asset_url": asset_url,
        "asset_api": asset_api,
        "repo": repo,
    }


def download_release_asset(release: dict[str, str], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _gh_exe():
        result = _run_gh(
            [
                "release",
                "download",
                release["tag"],
                "--repo",
                release["repo"],
                "--pattern",
                UPDATE_ASSET,
                "--dir",
                str(dest.parent),
                "--clobber",
            ],
            timeout=120,
        )
        downloaded = dest.parent / UPDATE_ASSET
        if result.returncode == 0 and downloaded.is_file():
            if downloaded.resolve() != dest.resolve():
                shutil.move(str(downloaded), str(dest))
            return
        detail = ((result.stderr or "") + "\n" + (result.stdout or "")).strip()
        log(f"gh release download failed: {detail}")
    token = (os.environ.get("HOME_PC_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip() or None
    url = release.get("asset_api") or release.get("asset_url")
    if not url:
        raise RuntimeError("没有可下载的更新包地址")
    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": "home-pc-power",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as handle:
        shutil.copyfileobj(resp, handle)


def _extract_update_root(extract_dir: Path) -> Path:
    for path in extract_dir.rglob("VERSION"):
        if path.is_file() and path.parent.joinpath("home_pc_power.py").is_file():
            return path.parent
    raise RuntimeError("更新包里没有找到程序文件")


def apply_update_zip(zip_path: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="home-pc-power-update-") as raw:
        root = Path(raw)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(root)
        source = _extract_update_root(root)
        try:
            new_version = (source / "VERSION").read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError("更新包没有 VERSION") from exc
        if not version_newer(new_version, app_version()):
            raise RuntimeError(f"更新包版本 {new_version} 不比当前新")
        for name in UPDATE_FILES:
            src = source / name
            if not src.is_file():
                if name in ("README.md",):
                    continue
                raise RuntimeError(f"更新包缺少 {name}")
            target = APP_DIR / name
            tmp = target.with_suffix(target.suffix + ".updating")
            shutil.copy2(src, tmp)
            os.replace(tmp, target)
        return new_version


def restart_after_update() -> None:
    launcher = APP_DIR / "start_home_pc.vbs"
    if not launcher.is_file():
        launcher = LAUNCHER_PATH
    subprocess.Popen(
        ["wscript.exe", "//nologo", str(launcher)],
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )


def check_for_update(force: bool = False) -> dict[str, str]:
    settings = load_update_settings()
    mode = settings["mode"]
    if mode == "off" and not force:
        return {"status": "off", "message": "已关闭更新检查"}
    release = fetch_latest_release(settings["repo"])
    settings["last_check"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    local = app_version()
    remote = release["version"]
    if not version_newer(remote, local):
        settings["last_result"] = f"已是最新 {local}"
        save_update_settings(settings)
        return {"status": "current", "message": f"已是最新版本 {local}", "version": local}
    if (not force) and settings.get("skipped") == remote and mode == "manual":
        settings["last_result"] = f"已跳过 {remote}"
        save_update_settings(settings)
        return {"status": "skipped", "message": f"已跳过版本 {remote}", "version": remote}
    settings["last_result"] = f"发现 {remote}"
    save_update_settings(settings)
    return {
        "status": "available",
        "message": f"发现新版本 {remote}（当前 {local}）",
        "version": remote,
        "tag": release["tag"],
        "repo": release["repo"],
        "asset_url": release.get("asset_url") or "",
        "asset_api": release.get("asset_api") or "",
        "name": release.get("name") or "",
        "body": release.get("body") or "",
    }


def install_update(release: dict[str, str]) -> str:
    with tempfile.TemporaryDirectory(prefix="home-pc-power-dl-") as raw:
        zip_path = Path(raw) / UPDATE_ASSET
        download_release_asset(release, zip_path)
        new_version = apply_update_zip(zip_path)
    settings = load_update_settings()
    settings["skipped"] = ""
    settings["last_result"] = f"已更新到 {new_version}"
    settings["last_check"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_update_settings(settings)
    log(f"updated to {new_version}")
    return new_version


def run_ssh(host: str, remote: str, timeout: int) -> subprocess.CompletedProcess[str]:
    command = [
        SSH,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"ConnectTimeout={timeout}",
        host,
        remote,
    ]
    log("ssh " + host + " " + remote)
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout + 20,
        creationflags=CREATE_NO_WINDOW,
    )


def nas_hosts() -> list[tuple[str, int]]:
    cached = load_state().get("nas_host")
    ordered = list(NAS_CANDIDATES)
    if cached:
        ordered.sort(key=lambda item: 0 if item[0] == cached else 1)
    return ordered


def remember_nas(host: str) -> None:
    state = load_state()
    state["nas_host"] = host
    save_state(state)


def pc_command(action: str) -> tuple[str, str]:
    last_error = "连不上家里的 NAS"
    for host, timeout in nas_hosts():
        try:
            command = workstation().power_command.strip()
            if not command:
                raise RuntimeError("未配置开机脚本")
            result = run_ssh(host, f"{command} {action}", timeout)
        except subprocess.TimeoutExpired:
            last_error = f"{host} 超时"
            log(last_error)
            continue
        output = (result.stdout or "") + (result.stderr or "")
        log(f"{host} rc={result.returncode} {output.strip()}")
        if result.returncode == 0:
            remember_nas(host)
            return host, output.strip()
        last_error = output.strip() or f"{host} 执行失败"
    raise RuntimeError(last_error)


def read_power() -> tuple[str, str]:
    host, output = pc_command("status")
    first = output.splitlines()[0].strip().lower() if output else ""
    if first not in ("on", "off"):
        raise RuntimeError("没有读到开关状态")
    return first, host


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        sock.close()


def tunnel_open() -> bool:
    ws = workstation()
    if not ws.enabled:
        return False
    return port_open(ws.port, ws.host, timeout=2.5)


_RDP_LOCK = threading.Lock()
_RDP_STARTED = 0.0


def _command_text(args: list[str]) -> str:
    result = subprocess.run(
        args,
        capture_output=True,
        timeout=15,
        creationflags=CREATE_NO_WINDOW,
    )
    raw = result.stdout or b""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:80]:
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _ssh_processes() -> list[tuple[int, str]]:
    text = _command_text(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name = 'ssh.exe'\" | ForEach-Object { '{0}{1}{2}' -f $_.ProcessId, [char]9, $_.CommandLine }",
        ]
    )
    found: list[tuple[int, str]] = []
    for line in text.splitlines():
        pid_text, _, command = line.partition("\t")
        if pid_text.strip().isdigit():
            found.append((int(pid_text.strip()), command))
    return found


def _aliyun_link_up(pid: int, host: str | None = None) -> bool:
    expected = workstation().host if host is None else host
    result = subprocess.run(
        ["netstat", "-ano", "-p", "tcp"],
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )
    marker = str(pid)
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] != "TCP" or parts[-1] != marker:
            continue
        remote = parts[2]
        state = parts[3].upper()
        if expected and remote.endswith(":22") and expected in remote and state == "ESTABLISHED":
            return True
    return False


def rdp_forward_health() -> str:
    ws = workstation()
    matches = [pid for pid, command in _ssh_processes() if ws.rdp_mark in command]
    if not matches:
        return "starting" if port_open(ws.rdp_port) else "down"
    listening = port_open(ws.rdp_port)
    linked = any(_aliyun_link_up(pid) for pid in matches)
    if listening and linked:
        return "up"
    if listening and time.monotonic() - _RDP_STARTED < 8:
        return "starting"
    return "down"


def _stop_rdp_forward(mark: str | None = None, port: int | None = None) -> None:
    ws = workstation()
    mark = ws.rdp_mark if mark is None else mark
    port = ws.rdp_port if port is None else port
    if port <= 0:
        return
    for pid, command in _ssh_processes():
        if mark not in command:
            continue
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F"],
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
        )
    for _ in range(20):
        if not port_open(port):
            return
        time.sleep(0.2)


def _start_rdp_forward() -> None:
    global _RDP_STARTED
    ws = workstation()
    if not ws.enabled:
        return
    if port_open(ws.rdp_port):
        log(f"{ws.rdp_port} 仍被占用，不重复挂接")
        return
    _RDP_STARTED = time.monotonic()
    subprocess.Popen(
        [
            SSH,
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            "-N",
            "-L",
            ws.rdp_mark,
            ws.ssh_host,
        ],
        creationflags=CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def update_rdp_forward(force: bool = False) -> str:
    if not workstation().enabled:
        return "down"
    with _RDP_LOCK:
        state = rdp_forward_health()
        if state == "up" and not force:
            return "up"
        if state == "starting" and not force:
            return "starting"
        log("更新远程桌面转发" if force else "远程桌面转发已断开，正在重挂")
        _stop_rdp_forward()
        _start_rdp_forward()
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if rdp_forward_health() == "up":
                log("远程桌面转发已挂上")
                return "up"
            time.sleep(0.4)
        return "starting" if port_open(workstation().rdp_port) else "down"


def ensure_rdp_tunnel() -> None:
    state = update_rdp_forward(force=False)
    deadline = time.monotonic() + 12
    while state != "up" and time.monotonic() < deadline:
        time.sleep(0.4)
        state = rdp_forward_health()
    if state != "up" and not port_open(workstation().rdp_port):
        raise RuntimeError("远程桌面转发没有接上")


LLM_ROOT = Path(r"D:\llmwiki")
LLM_DATA = Path(r"D:\llmwiki-data")
LLM_PAGE = "http://127.0.0.1:3000/wikis"
_LLM_LOCK = threading.Lock()
_LLM_STARTED_AT = 0.0


def _node_exe() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    for candidate in (
        Path(r"E:\nvm4w\nodejs\node.exe"),
        Path(os.environ.get("ProgramFiles", "")) / "nodejs" / "node.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def llm_wiki_ports() -> tuple[bool, bool]:
    return port_open(8000, timeout=0.3), port_open(3000, timeout=0.3)


def start_llm_wiki() -> None:
    global _LLM_STARTED_AT
    api_up, web_up = llm_wiki_ports()
    if api_up and web_up:
        _set_local("wiki", "on", "运行中")
        return
    if _LLM_STARTED_AT and time.monotonic() - _LLM_STARTED_AT < 40:
        _set_local("wiki", "busy", "正在启动")
        return
    if api_up or web_up:
        _set_local("wiki", "busy", "正在启动")
        return
    db = LLM_DATA / ".llmwiki" / "index.db"
    if not db.exists():
        _set_local("wiki", "bad", "未初始化")
        log(f"LLM Wiki 没有初始化 {db}")
        return
    py = LLM_ROOT / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        py = Path(sys.executable)
    node = _node_exe()
    next_js = LLM_ROOT / "web" / "node_modules" / "next" / "dist" / "bin" / "next"
    if node is None or not next_js.is_file():
        _set_local("wiki", "bad", "缺少程序")
        log(f"LLM Wiki 启动文件不齐 node={node} next={next_js.exists()}")
        return
    env = os.environ.copy()
    env["MODE"] = "local"
    env["WORKSPACE_PATH"] = str(LLM_DATA)
    env["DATABASE_URL"] = ""
    env["APP_URL"] = "http://localhost:3000"
    env["API_URL"] = "http://localhost:8000"
    hidden = dict(
        creationflags=CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    log("启动 LLM Wiki")
    _LLM_STARTED_AT = time.monotonic()
    subprocess.Popen(
        [str(py), "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=str(LLM_ROOT / "api"),
        env=env,
        **hidden,
    )
    web_env = env.copy()
    web_env["NEXT_PUBLIC_MODE"] = "local"
    web_env["NEXT_PUBLIC_API_URL"] = "http://localhost:8000"
    subprocess.Popen(
        [node, str(next_js), "dev", "--webpack", "--port", "3000", "--hostname", "127.0.0.1"],
        cwd=str(LLM_ROOT / "web"),
        env=web_env,
        **hidden,
    )
    _set_local("wiki", "busy", "正在启动")


def llm_wiki_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            with _LLM_LOCK:
                api_up, web_up = llm_wiki_ports()
                if api_up and web_up:
                    _set_local("wiki", "on", "运行中")
                else:
                    start_llm_wiki()
        except Exception:
            log(traceback.format_exc())
            _set_local("wiki", "bad", "没启动")
        if stop_event.wait(4):
            return


def open_llm_wiki() -> None:
    with _LLM_LOCK:
        api_up, web_up = llm_wiki_ports()
        if not (api_up and web_up):
            start_llm_wiki()
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        api_up, web_up = llm_wiki_ports()
        if api_up and web_up:
            os.startfile(LLM_PAGE)
            _set_local("wiki", "on", "运行中")
            return
        time.sleep(0.5)
    _set_local("wiki", "bad", "没打开")
    log("LLM Wiki 页面没有打开")


def open_mstsc_to(host: str, port: int) -> None:
    target = host if port in (0, 3389) else f"{host}:{port}"
    subprocess.Popen(
        ["mstsc.exe", f"/v:{target}"],
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )
    _resize_mstsc_window()


def open_mstsc() -> None:
    open_mstsc_to("127.0.0.1", workstation().rdp_port)


def refresh_rdp_links() -> None:
    for rdp in local_links().rdps:
        try:
            ok = port_open(rdp.port, rdp.host, timeout=0.8)
        except Exception:
            log(traceback.format_exc())
            ok = False
        if ok:
            _set_local(rdp.key, "on", rdp.target)
        else:
            _set_local(rdp.key, "off", "连不上")


def _resize_mstsc_window() -> None:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        hwnd = win32gui.FindWindow(None, "远程桌面连接")
        if hwnd:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if bottom - top < 400 or right - left < 540:
                win32gui.SetWindowPos(hwnd, None, left, max(40, top - 40), 560, 420, win32con.SWP_NOZORDER)
            return
        time.sleep(0.2)



def company_rdp_health() -> str:
    desktop = company_desktop()
    if not desktop.enabled:
        return "down"
    return "up" if port_open(desktop.rdp_port, desktop.host, 1.2) else "down"


def wait_company_rdp(seconds: float = 6) -> str:
    deadline = time.monotonic() + seconds
    state = "down"
    while True:
        state = company_rdp_health()
        if state == "up" or time.monotonic() >= deadline:
            return state
        time.sleep(0.2)


def allow_company_rdp() -> None:
    result = run_ssh("yellowcow", "/usr/local/sbin/frp-rdp-allow-ssh-client.sh", 8)
    lines: list[str] = []
    for line in ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines():
        text = line.strip()
        if not text or text.startswith("**"):
            continue
        if "post-quantum" in text or "store now, decrypt later" in text or "openssh.com/pq" in text:
            continue
        lines.append(text)
    detail = " ".join(lines)
    log(f"company allow rc={result.returncode} {detail}")
    if result.returncode != 0:
        raise RuntimeError(detail or "没能更新公司远程的放行地址")


def open_company_mstsc() -> None:
    desktop = company_desktop()
    if not desktop.enabled:
        raise RuntimeError("未配置公司电脑远程桌面")
    subprocess.Popen(
        ["mstsc.exe", f"/v:{desktop.target}"],
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )
    _resize_mstsc_window()


_LOCAL_LOCK = threading.Lock()
_LOCAL = {
    "tunnel_state": "busy",
    "tunnel_text": "正在连接",
    "z_state": "busy",
    "z_text": "正在挂载",
    "y_state": "busy",
    "y_text": "正在挂载",
    "wiki_state": "busy",
    "wiki_text": "正在检查",
    "frp_company_state": "busy",
    "frp_company_text": "正在检查",
    "frp_company_orca_state": "busy",
    "frp_company_orca_text": "正在检查",
    "frp_laptop_orca_state": "busy",
    "frp_laptop_orca_text": "正在检查",
    "frp_workstation_state": "busy",
    "frp_workstation_text": "正在检查",
}
_REVERSE_LOCK = threading.Lock()
_REVERSE_PROC: subprocess.Popen[bytes] | None = None
FRP_WATCHES = (
    ("frp_company", "公司电脑主 FRP", 2374),
    ("frp_company_orca", "公司电脑 Orca FRP", 26768),
    ("frp_laptop_orca", "笔记本 Orca FRP", 26769),
    ("frp_workstation", "工作站 FRP", 22422),
)
_FRP_LISTEN_LOCK = threading.Lock()
_FRP_LISTEN_CACHE: tuple[float, frozenset[int] | None] = (0.0, None)


def _set_local(key: str, state: str, text: str) -> None:
    with _LOCAL_LOCK:
        _LOCAL[f"{key}_state"] = state
        _LOCAL[f"{key}_text"] = text


def local_snapshot() -> dict[str, str]:
    with _LOCAL_LOCK:
        return dict(_LOCAL)


def _decode_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:400]:
        return raw.decode("utf-16", errors="replace").replace("\x00", "")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _run_hidden(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        args,
        capture_output=True,
        timeout=timeout,
        cwd=str(DATA_DIR),
        creationflags=CREATE_NO_WINDOW,
    )


def _ps_quote(text: str) -> str:
    return text.replace("'", "''")


def _share_modes(shares: tuple[ShareLink, ...]) -> dict[str, str]:
    if not shares:
        return {}
    parts = ["$ErrorActionPreference='SilentlyContinue'"]
    for share in shares:
        letter = _ps_quote(share.letter)
        prefix = _ps_quote(share.resolved_prefix)
        wan = _ps_quote(share.resolved_wan_match)
        key = _ps_quote(share.key)
        parts.append(
            f"$m=Get-SmbMapping -LocalPath '{letter}';"
            f"$prefix='{prefix}';"
            f"$wan='{wan}';"
            "$want=''; if ($prefix) { $want=$prefix.TrimEnd('\\') };"
            "$got=''; if ($m -and $m.RemotePath) { $got=([string]$m.RemotePath).TrimEnd('\\') };"
            "$matched=$false;"
            "if ($want -and $got -and (($got -eq $want) -or $got.StartsWith($want + '\\'))) { $matched=$true };"
            f"$letterUp=$false; try {{ $letterUp=[bool](Test-Path -LiteralPath '{letter}\\') }} catch {{ $letterUp=$false }};"
            f"$fuse=$false; $disk=Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='{letter}'\"; "
            "if ($disk -and $disk.FileSystem -and ($disk.FileSystem -match 'FUSE|rclone')) { $fuse=$true };"
            "$substHit=$false; foreach ($line in @(subst)) { "
            f"if ($line -like '{letter}\\:*') {{ $substHit=$true }} }}; "
            "$mode='down';"
            "if ($matched -and $m.Status -eq 'Ok') { $mode='lan' } "
            "elseif ($wan) { "
            "$hit=@(Get-CimInstance Win32_Process -Filter \"Name='rclone.exe'\" | "
            f"Where-Object {{ $_.CommandLine -and ($_.CommandLine -match [regex]::Escape($wan)) -and ($_.CommandLine -match [regex]::Escape('{letter}')) }}); "
            "if ($hit.Count -eq 0 -and ($fuse -or $substHit)) { $hit=@('fallback') }; "
            "if ($hit.Count -gt 0) { $mode='wan' } elseif ($matched) { $mode='stale' } elseif ($m -or $letterUp) { $mode='other' } "
            "} elseif ($matched) { $mode='stale' } "
            "elseif ($m -and -not $prefix -and $m.Status -eq 'Ok') { $mode='lan' } "
            "elseif ($m -and -not $prefix) { $mode='stale' } "
            "elseif ($letterUp) { $mode='other' }; "
            "if ($mode -eq 'lan' -and -not $letterUp) { $mode='stale' }; "
            "if ($mode -eq 'wan' -and -not $letterUp) { $mode='stale' }; "
            f"Write-Output ('{key}|' + $mode)"
        )
    result = _run_hidden(
        ["powershell.exe", "-NoProfile", "-Command", ";".join(parts)],
        timeout=25,
    )
    if result.returncode != 0:
        err = _decode_bytes((result.stdout or b"") + (result.stderr or b"")).strip()
        log(f"读取共享盘失败 {err[-300:]}")
    text_out = _decode_bytes(result.stdout or b"").strip().splitlines()
    found: dict[str, str] = {}
    allowed = {"lan", "wan", "other", "stale", "down"}
    for line in text_out:
        key, _, mode = line.strip().partition("|")
        if key and mode in allowed:
            found[key] = mode
    for share in shares:
        found.setdefault(share.key, "down")
    return found


def _apply_share_mode(share: ShareLink, mode: str, code: int | None) -> None:
    if share.resolved_wan_match:
        views = {
            "lan": ("on", "局域网"),
            "wan": ("on", "外网"),
            "other": ("bad", "盘符被占用"),
            "stale": ("bad", "不通"),
            "down": ("off", "未挂上"),
        }
    else:
        views = {
            "lan": ("on", "已挂上"),
            "wan": ("on", "外网"),
            "other": ("bad", "盘符被占用"),
            "stale": ("bad", "不通"),
            "down": ("off", "未挂上"),
        }
    state, text = views.get(mode, ("off", "未挂上"))
    if mode == "down" and code not in (None, 0):
        state, text = "bad", "失败"
    elif mode == "down" and code == 0 and share.offline_text:
        state, text = "off", share.offline_text
    _set_local(share.key, state, text)


_SHARE_REFRESH_LOCK = threading.Lock()


def refresh_shares(run_scripts: bool, only_keys: set[str] | None = None) -> None:
    shares = local_links().shares
    if not shares:
        return
    if not _SHARE_REFRESH_LOCK.acquire(blocking=False):
        return
    try:
        codes: dict[str, int | None] = {}
        skipped: set[str] = set()
        targets = tuple(share for share in shares if only_keys is None or share.key in only_keys)
        if run_scripts:
            for share in targets:
                write_share_mount_config(share)
            write_share_bootstrap(
                LocalLinks(tunnel=local_links().tunnel, shares=shares, rdps=local_links().rdps)
            )
            for share in targets:
                path = Path(share.script)
                _set_local(share.key, "busy", "正在挂载")
                if not path.is_file():
                    log(f"找不到挂载脚本 {path}")
                    _set_local(share.key, "bad", "无脚本")
                    skipped.add(share.key)
                    continue
                log(f"挂载 {path.name}")
                try:
                    result = _run_hidden(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(path),
                        ],
                        timeout=120,
                    )
                except subprocess.TimeoutExpired:
                    log(f"{path.name} 超时")
                    _set_local(share.key, "bad", "超时")
                    skipped.add(share.key)
                    continue
                output = _decode_bytes((result.stdout or b"") + (result.stderr or b"")).strip()
                log(f"{path.name} rc={result.returncode} {output[-300:]}")
                codes[share.key] = result.returncode
        try:
            modes = _share_modes(shares)
        except Exception:
            log(traceback.format_exc())
            return
        for share in shares:
            if share.key in skipped:
                continue
            _apply_share_mode(share, modes.get(share.key, "down"), codes.get(share.key))
        summary = " ".join(f"{share.letter}={modes.get(share.key, 'down')}" for share in shares)
        log(f"共享盘 {summary}")
    finally:
        _SHARE_REFRESH_LOCK.release()


def share_watch_loop(stop_event: threading.Event) -> None:
    """定时复查共享盘；状态与资源管理器不一致时自动重挂。"""
    if stop_event.wait(12):
        return
    while not stop_event.is_set():
        try:
            shares = local_links().shares
            if shares:
                refresh_shares(False)
                snap = local_snapshot()
                if any(snap.get(f"{share.key}_state") == "busy" for share in shares):
                    pass
                elif any(snap.get(f"{share.key}_state") in ("off", "bad") for share in shares):
                    log("共享盘状态异常，自动重新挂载")
                    refresh_shares(True)
        except Exception:
            log(traceback.format_exc())
        if stop_event.wait(15):
            return


def _kill_pid(pid: int, tree: bool) -> None:
    args = ["taskkill", "/PID", str(pid), "/F"]
    if tree:
        args.insert(3, "/T")
    subprocess.run(args, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)


def _process_lines(image: str) -> list[tuple[int, str]]:
    text = _decode_bytes(
        _run_hidden(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                (
                    f"Get-CimInstance Win32_Process -Filter \"Name = '{image}'\" | "
                    "ForEach-Object { '{0}{1}{2}' -f $_.ProcessId, [char]9, $_.CommandLine }"
                ),
            ],
            timeout=20,
        ).stdout
        or b""
    )
    found: list[tuple[int, str]] = []
    for line in text.splitlines():
        pid_text, _, command = line.partition("\t")
        if pid_text.strip().isdigit():
            found.append((int(pid_text.strip()), command))
    return found


def _frpc_pids() -> set[str]:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq frpc.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )
    pids: set[str] = set()
    for line in (result.stdout or "").splitlines():
        parts = [part.strip().strip('"') for part in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == "frpc.exe" and parts[1].isdigit():
            pids.add(parts[1])
    return pids


def _frpc_link_up(host: str) -> bool:
    pids = _frpc_pids()
    if not pids or not host:
        return False
    result = subprocess.run(
        ["netstat", "-ano", "-p", "tcp"],
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] != "TCP" or parts[-1] not in pids:
            continue
        remote = parts[2]
        state = parts[3].upper()
        if remote.endswith(":7000") and host in remote and state == "ESTABLISHED":
            return True
    return False


def _ssh_exe() -> str:
    for path in (SSH, r"C:\Program Files\OpenSSH\ssh.exe", shutil.which("ssh") or ""):
        if path and Path(path).is_file():
            return path
    return SSH


def _query_frps_listening_ports() -> frozenset[int] | None:
    try:
        result = subprocess.run(
            [
                _ssh_exe(),
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-o",
                "ConnectTimeout=8",
                "yellowcow",
                "ss -lntH",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    found: set[int] = set()
    text = result.stdout or ""
    for _key, _title, port in FRP_WATCHES:
        if re.search(rf":{port}(?:\s|$)", text):
            found.add(port)
    return frozenset(found)


def _frps_listening_ports() -> frozenset[int] | None:
    global _FRP_LISTEN_CACHE
    now = time.monotonic()
    with _FRP_LISTEN_LOCK:
        stamp, cached = _FRP_LISTEN_CACHE
        if cached is not None and now - stamp < 3:
            return cached
    ports = _query_frps_listening_ports()
    with _FRP_LISTEN_LOCK:
        _FRP_LISTEN_CACHE = (time.monotonic(), ports)
    return ports


def _frp_watch_fallback(port: int) -> bool:
    host = local_links().tunnel.check_host or "47.99.59.211"
    if port == 2374:
        return port_open(2388, host, 1.2) or port_open(2391, host, 1.2)
    if port_open(port, host, 1.2):
        return True
    if port == 26768:
        return _http_reachable("https://orca.zupuapp.top")
    if port == 26769:
        return _http_reachable("https://laptop-orca.zupuapp.top")
    return False


def _http_reachable(url: str) -> bool:
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=8) as response:
            return 200 <= int(response.status) < 400
    except urllib.error.HTTPError:
        return False
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _frp_watch_up(port: int) -> bool | None:
    ports = _frps_listening_ports()
    if ports is not None:
        return port in ports
    return _frp_watch_fallback(port)


def _company_main_frp_up(host: str) -> bool:
    up = _frp_watch_up(2374)
    if up is not None:
        return bool(up)
    return _frpc_link_up(host)


def _refresh_frpc_state() -> None:
    tunnel = local_links().tunnel
    if _company_main_frp_up(tunnel.check_host):
        state, text = "on", f"{tunnel.kind_label} {tunnel.reverse_port} 已接通"
    elif _frpc_pids():
        state, text = "busy", f"{tunnel.kind_label} 正在连接"
    else:
        state, text = "off", f"{tunnel.kind_label} 未运行"
    previous = local_snapshot()
    if previous.get("tunnel_state") != state or previous.get("tunnel_text") != text:
        log(f"反向隧道 {text}")
    _set_local("tunnel", state, text)


def _refresh_frp_watches() -> None:
    previous = local_snapshot()
    for key, title, port in FRP_WATCHES:
        try:
            up = _frp_watch_up(port)
        except Exception:
            log(traceback.format_exc())
            up = None
        if up is True:
            state, text = "on", "已接通"
        elif up is False:
            state, text = "off", "掉线"
        else:
            state, text = "bad", "没读到"
        if previous.get(f"{key}_state") != state or previous.get(f"{key}_text") != text:
            log(f"{title} {text}")
        _set_local(key, state, text)


def frp_watch_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            _refresh_frp_watches()
        except Exception:
            log(traceback.format_exc())
        if stop_event.wait(5):
            return


FRPC_DIR = Path(r"C:\ProgramData\frpc")
FRPC_EXE = FRPC_DIR / "frpc.exe"
FRPC_MAIN_CMD = FRPC_DIR / "run-frpc.cmd"
FRPC_ORCA_START = (
    Path(os.environ.get("APPDATA") or "")
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
    / "frpc-orca.cmd"
)
REMOTE_FRP_KEYS = (
    ("frp_laptop_orca", "笔记本 Orca FRP"),
    ("frp_workstation", "工作站 FRP"),
)


def _invalidate_frp_cache() -> None:
    global _FRP_LISTEN_CACHE
    with _FRP_LISTEN_LOCK:
        _FRP_LISTEN_CACHE = (0.0, None)


def _pid_command_line(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(0)
        ctypes.windll.ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(size))
        if size.value <= 0:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        status = ctypes.windll.ntdll.NtQueryInformationProcess(
            handle, 60, buf, size.value, ctypes.byref(size)
        )
        if status != 0:
            return ""

        class UNICODE_STRING(ctypes.Structure):
            _fields_ = [
                ("Length", ctypes.c_ushort),
                ("MaximumLength", ctypes.c_ushort),
                ("Buffer", ctypes.c_void_p),
            ]

        text = UNICODE_STRING.from_buffer_copy(buf.raw[: ctypes.sizeof(UNICODE_STRING)])
        if not text.Buffer or not text.Length:
            return ""
        raw = ctypes.string_at(text.Buffer, text.Length)
        return raw.decode("utf-16le", "replace")
    except Exception:
        return ""
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _frpc_process_rows() -> list[tuple[int, str, str]]:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq frpc.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )
    rows: list[tuple[int, str, str]] = []
    for line in (result.stdout or "").splitlines():
        parts = [part.strip().strip('"') for part in line.split(",")]
        if len(parts) >= 3 and parts[0].lower() == "frpc.exe" and parts[1].isdigit():
            pid = int(parts[1])
            rows.append((pid, parts[2], _pid_command_line(pid)))
    return rows


def _frpc_config_running(config_name: str) -> bool:
    needle = config_name.lower()
    for _pid, _session, command in _frpc_process_rows():
        if needle in command.lower():
            return True
    return False


def _main_frpc_process_present() -> bool:
    rows = _frpc_process_rows()
    for _pid, session, command in rows:
        low = command.lower()
        if "frpc-orca.toml" in low:
            continue
        if "frpc.toml" in low:
            return True
        if session.lower() == "services":
            return True
    return False


def _start_hidden_command(args: list[str], cwd: Path | None = None) -> None:
    subprocess.Popen(
        args,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )


def _start_local_main_frpc() -> None:
    if _main_frpc_process_present():
        log("公司电脑主 FRP 进程还在，没有强行重启")
        return
    started = False
    try:
        query = subprocess.run(
            ["schtasks", "/Query", "/TN", "frpc-desktop"],
            capture_output=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        if query.returncode == 0:
            run = subprocess.run(
                ["schtasks", "/Run", "/TN", "frpc-desktop"],
                capture_output=True,
                timeout=15,
                creationflags=CREATE_NO_WINDOW,
            )
            started = run.returncode == 0
            log("已按现有计划任务拉起公司电脑主 FRP" if started else "计划任务拉起公司电脑主 FRP 失败")
    except (OSError, subprocess.TimeoutExpired):
        started = False
    if started:
        return
    if FRPC_MAIN_CMD.is_file():
        _start_hidden_command(["cmd.exe", "/c", str(FRPC_MAIN_CMD)], FRPC_DIR)
        log("已按现有启动脚本拉起公司电脑主 FRP")
        return
    if FRPC_EXE.is_file() and (FRPC_DIR / "frpc.toml").is_file():
        _start_hidden_command([str(FRPC_EXE), "-c", str(FRPC_DIR / "frpc.toml")], FRPC_DIR)
        log("已按现有程序拉起公司电脑主 FRP")
        return
    log("找不到公司电脑主 FRP 的现有启动方式")


def _start_local_orca_frpc() -> None:
    if _frpc_config_running("frpc-orca.toml"):
        log("公司电脑 Orca FRP 进程还在，没有强行重启")
        return
    if FRPC_ORCA_START.is_file():
        _start_hidden_command(["cmd.exe", "/c", str(FRPC_ORCA_START)], FRPC_ORCA_START.parent)
        log("已按现有启动项拉起公司电脑 Orca FRP")
        return
    orca_cfg = FRPC_DIR / "frpc-orca.toml"
    if FRPC_EXE.is_file() and orca_cfg.is_file():
        _start_hidden_command([str(FRPC_EXE), "-c", str(orca_cfg)], FRPC_DIR)
        log("已按现有程序拉起公司电脑 Orca FRP")
        return
    log("找不到公司电脑 Orca FRP 的现有启动方式")


def recover_abnormal_mounts() -> None:
    log("重新挂载：先检查共享盘和本机隧道")
    shares = local_links().shares
    try:
        modes = _share_modes(shares) if shares else {}
    except Exception:
        log(traceback.format_exc())
        modes = {}
    bad_keys: set[str] = set()
    for share in shares:
        mode = modes.get(share.key, "down")
        if mode in ("lan", "wan"):
            log(f"{share.title} 正常，保持不动")
        else:
            bad_keys.add(share.key)
            log(f"{share.title} 不正常，准备重新挂载")
    if bad_keys:
        refresh_shares(True, only_keys=bad_keys)
    elif shares:
        refresh_shares(False)

    _invalidate_frp_cache()
    _refresh_frp_watches()
    snap = local_snapshot()
    if snap.get("frp_company_state") == "on":
        log("公司电脑主 FRP 正常，保持不动")
    else:
        log("公司电脑主 FRP 不正常，准备拉起")
        _start_local_main_frpc()
    if snap.get("frp_company_orca_state") == "on":
        log("公司电脑 Orca FRP 正常，保持不动")
    else:
        log("公司电脑 Orca FRP 不正常，准备拉起")
        _start_local_orca_frpc()
    for key, title in REMOTE_FRP_KEYS:
        if snap.get(f"{key}_state") == "on":
            log(f"{title} 正常，保持不动")
        else:
            log(f"{title} 在别的电脑上，本机重新挂载不能拉起")

    deadline = time.time() + 10
    while time.time() < deadline:
        _invalidate_frp_cache()
        _refresh_frp_watches()
        snap = local_snapshot()
        if snap.get("frp_company_state") == "on" and snap.get("frp_company_orca_state") == "on":
            break
        time.sleep(1)
    if shares:
        refresh_shares(False)
    _refresh_frp_watches()


def _stop_legacy_reverse() -> None:
    spec = local_links().tunnel.reverse_spec
    for pid, command in _process_lines("powershell.exe"):
        if "start-reverse.ps1" in command:
            log(f"结束原来的反向隧道窗口 {pid}")
            _kill_pid(pid, tree=True)
    for pid, command in _ssh_processes():
        if spec in command:
            log(f"结束已有的反向隧道 {pid}")
            _kill_pid(pid, tree=False)


def _spawn_laptop_reverse() -> subprocess.Popen[bytes]:
    tunnel = local_links().tunnel
    return subprocess.Popen(
        [
            SSH,
            "-N",
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-R",
            tunnel.reverse_spec,
            tunnel.ssh_host,
        ],
        creationflags=CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def _kill_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.kill()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        log("反向隧道进程没有马上退出")


def _note_reverse_proc(proc: subprocess.Popen[bytes] | None) -> None:
    global _REVERSE_PROC
    with _REVERSE_LOCK:
        _REVERSE_PROC = proc


def stop_laptop_reverse() -> None:
    with _REVERSE_LOCK:
        proc = _REVERSE_PROC
    _kill_proc(proc)


def _refresh_reverse_state(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    tunnel = local_links().tunnel
    linked = _aliyun_link_up(proc.pid, tunnel.check_host)
    opened = port_open(tunnel.reverse_port, tunnel.check_host, 1.2) if linked and tunnel.enabled else False
    kind = tunnel.kind_label
    if linked and opened:
        _set_local("tunnel", "on", f"{kind} {tunnel.reverse_port} 已接通")
    elif linked:
        _set_local("tunnel", "busy", f"{kind} 端口未开")
    else:
        _set_local("tunnel", "busy", f"{kind} 正在连接")


def laptop_reverse_loop(stop_event: threading.Event) -> None:
    legacy_cleared = False
    while not stop_event.is_set():
        tunnel = local_links().tunnel
        if not tunnel.enabled:
            stop_laptop_reverse()
            if stop_event.wait(1):
                return
            continue
        if tunnel.provider == "frpc":
            stop_laptop_reverse()
            try:
                _refresh_frpc_state()
            except Exception:
                log(traceback.format_exc())
                _set_local("tunnel", "bad", f"{tunnel.kind_label} 没读到")
            if stop_event.wait(5):
                return
            continue
        if not legacy_cleared:
            legacy_cleared = True
            try:
                _stop_legacy_reverse()
            except Exception:
                log(traceback.format_exc())
        _set_local("tunnel", "busy", f"{tunnel.kind_label} 正在连接")
        try:
            proc = _spawn_laptop_reverse()
        except Exception:
            log(traceback.format_exc())
            _set_local("tunnel", "bad", f"{tunnel.kind_label} 没启动")
            if stop_event.wait(5):
                return
            continue
        _note_reverse_proc(proc)
        log(f"本机反向隧道已启动 {proc.pid}")
        while proc.poll() is None:
            if stop_event.is_set() or not local_links().tunnel.enabled:
                _kill_proc(proc)
                _note_reverse_proc(None)
                if stop_event.is_set():
                    return
                break
            try:
                _refresh_reverse_state(proc)
            except Exception:
                log(traceback.format_exc())
            if stop_event.wait(5):
                _kill_proc(proc)
                _note_reverse_proc(None)
                return
        if proc.poll() is None:
            continue
        code = proc.returncode
        _note_reverse_proc(None)
        log(f"本机反向隧道退出 {code}")
        _set_local("tunnel", "bad", f"{local_links().tunnel.kind_label} 重连中")
        if stop_event.wait(5):
            return


STARTUP_TASK = "功能管理"
OLD_STARTUP_TASK = "家里工作站"


def _powershell(script: str, timeout: int = 30) -> tuple[int, str, str]:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = _run_hidden(
        ["powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
        timeout,
    )
    out = _decode_bytes(result.stdout or b"").strip()
    err = _decode_bytes(result.stderr or b"").strip()
    return result.returncode, out, err


def _startup_shortcut() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "功能管理.lnk"


def _ps_literal(text: str) -> str:
    return text.replace("'", "''")


def _startup_shortcut_on() -> bool:
    path = _startup_shortcut()
    if not path.is_file():
        return False
    code, out, _err = _powershell(
        "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'; "
        f"$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut('{_ps_literal(str(path))}'); "
        "if ($lnk.Arguments -like '*--startup*') { 'on' } else { 'off' }"
    )
    return code == 0 and bool(out) and out.splitlines()[-1].strip() == "on"


def _write_startup_shortcut() -> None:
    path = _startup_shortcut()
    path.parent.mkdir(parents=True, exist_ok=True)
    vbs = _ps_literal(str(LAUNCHER_PATH))
    dest = _ps_literal(str(path))
    work = _ps_literal(str(LAUNCHER_PATH.parent))
    ico = _ps_literal(str(ICON_PATH))
    code, out, err = _powershell(
        "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Stop'; "
        "$shell = New-Object -ComObject WScript.Shell; "
        f"$lnk = $shell.CreateShortcut('{dest}'); "
        "$lnk.TargetPath = \"$env:SystemRoot\\System32\\wscript.exe\"; "
        f"$lnk.Arguments = '//nologo \"{vbs}\" --startup'; "
        f"$lnk.WorkingDirectory = '{work}'; "
        "$lnk.WindowStyle = 7; "
        "$lnk.Description = '功能管理'; "
        f"if (Test-Path -LiteralPath '{ico}') {{ $lnk.IconLocation = '{ico}' }}; "
        "$lnk.Save()"
    )
    if code != 0:
        raise RuntimeError(err or out or "开机启动没有写入启动文件夹")


def _remove_startup_shortcut() -> None:
    path = _startup_shortcut()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log(traceback.format_exc())


def startup_task_state() -> str:
    code, out, err = _powershell(
        "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'; "
        f"$t = Get-ScheduledTask -TaskName '{STARTUP_TASK}'; "
        "if (-not $t) { 'missing' } elseif ($t.Settings.Enabled) { 'on' } else { 'off' }"
    )
    if code != 0:
        log(f"读取开机启动失败 {err or out}")
        line = "missing"
    else:
        line = out.splitlines()[-1].strip() if out else "missing"
        if line not in ("on", "off", "missing"):
            line = "missing"
    if line == "on" or _startup_shortcut_on():
        return "on"
    return line


def set_startup_task(enabled: bool) -> None:
    if not enabled:
        _remove_startup_shortcut()
        code, out, err = _powershell(
            "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Stop'; "
            f"Disable-ScheduledTask -TaskName '{STARTUP_TASK}' | Out-Null"
        )
        detail = err or out
        if code != 0 and "cannot find" not in detail.lower() and "找不到" not in detail and "拒绝访问" not in detail:
            raise RuntimeError(detail or "关闭开机启动失败")
        log("开机启动已关闭")
        _powershell(
            "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'; "
            f"Unregister-ScheduledTask -TaskName '{OLD_STARTUP_TASK}' -Confirm:$false"
        )
        return
    vbs = str(LAUNCHER_PATH).replace("'", "''")
    user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    user = user.replace("'", "''")
    script = f"""
$ProgressPreference = 'SilentlyContinue'
$ErrorActionPreference = 'Stop'
$vbs = '{vbs}'
$user = '{user}'
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\\System32\\wscript.exe" -Argument ('//nologo "' + $vbs + '" --startup')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = 'PT15S'
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName '{STARTUP_TASK}' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
"""
    code, out, err = _powershell(script)
    if code != 0:
        detail = err or out
        if "拒绝访问" not in detail and "0x80070005" not in detail.lower():
            raise RuntimeError(detail or "打开开机启动失败")
        log("计划任务没有权限，开机启动改由启动文件夹负责")
        _write_startup_shortcut()
    else:
        _remove_startup_shortcut()
    log("开机启动已打开")
    _powershell(
        "$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'; "
        f"Unregister-ScheduledTask -TaskName '{OLD_STARTUP_TASK}' -Confirm:$false"
    )


def focus_existing() -> None:
    user32 = ctypes.windll.user32
    hwnd = 0
    for _ in range(15):
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd:
            break
        time.sleep(0.2)
    if not hwnd:
        return
    user32.ShowWindow(hwnd, 5)
    user32.ShowWindow(hwnd, 9)
    user32.keybd_event(0x12, 0, 0, 0)
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(0x12, 0, 2, 0)


def vault_file() -> Path | None:
    if not VAULT_OPEN_PS1.is_file():
        return None
    try:
        text = VAULT_OPEN_PS1.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("$vol"):
            continue
        _, _, raw = stripped.partition("=")
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
            raw = raw[1:-1].replace("''", "'")
        return Path(raw) if raw else None
    return None


def vault_configured() -> bool:
    path = vault_file()
    return path is not None and path.is_file()


def vault_mounted() -> bool:
    return vault_configured() and Path("M:\\").exists()


def run_vault_task(action: str) -> None:
    names = {"open": r"密盘\打开", "close": r"密盘\关闭", "create": r"密盘\创建"}
    subprocess.Popen(
        ["schtasks.exe", "/Run", "/TN", names[action]],
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )


def already_running(focus: bool = True) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle or ctypes.get_last_error() == 183:
        if focus:
            try:
                SHOW_FLAG.write_text("1", encoding="utf-8")
            except OSError:
                log(traceback.format_exc())
            focus_existing()
        return True
    globals()["_MUTEX"] = handle
    return False


class TrayIcon:
    WM_TRAY = win32con.WM_USER + 20
    ID_SHOW = 1024
    ID_EXIT = 1025

    def __init__(self, on_show, on_exit) -> None:
        self.on_show = on_show
        self.on_exit = on_exit
        self.hicon = win32gui.LoadImage(
            0,
            str(ICON_PATH),
            win32con.IMAGE_ICON,
            32,
            32,
            win32con.LR_LOADFROMFILE,
        )
        if not self.hicon:
            self.hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = win32api.GetModuleHandle(None)
        window_class.lpszClassName = f"HomeWorkstationTray{os.getpid()}"
        window_class.lpfnWndProc = self._wndproc
        self._class_atom = win32gui.RegisterClass(window_class)
        self.hwnd = win32gui.CreateWindow(
            self._class_atom,
            "HomeWorkstationTray",
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            window_class.hInstance,
            None,
        )
        self._notify(win32gui.NIM_ADD, TITLE)

    def _nid(self, tip: str):
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        return (self.hwnd, 0, flags, self.WM_TRAY, self.hicon, tip[:127])

    def _notify(self, action: int, tip: str) -> None:
        win32gui.Shell_NotifyIcon(action, self._nid(tip))

    def set_tip(self, tip: str) -> None:
        self._notify(win32gui.NIM_MODIFY, tip)

    def remove(self) -> None:
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, self._nid(TITLE))
        except Exception:
            log(traceback.format_exc())

    def pump(self) -> None:
        win32gui.PumpWaitingMessages()

    def _popup(self) -> None:
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, self.ID_SHOW, "显示")
        win32gui.AppendMenu(menu, win32con.MF_STRING, self.ID_EXIT, "退出")
        pos = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.hwnd)
        win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON,
            pos[0],
            pos[1],
            0,
            self.hwnd,
            None,
        )
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(menu)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            return self._dispatch(hwnd, msg, wparam, lparam)
        except Exception:
            log(traceback.format_exc())
            return 0

    def _dispatch(self, hwnd, msg, wparam, lparam):
        if msg == self.WM_TRAY:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK, win32con.WM_RBUTTONUP):
                log(f"tray click {lparam}")
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.on_show()
            elif lparam == win32con.WM_RBUTTONUP:
                self._popup()
            return 0
        if msg == win32con.WM_COMMAND:
            command = win32api.LOWORD(wparam)
            if command == self.ID_SHOW:
                self.on_show()
            elif command == self.ID_EXIT:
                self.on_exit()
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)


class App:
    def __init__(self, startup: bool = False) -> None:
        import tkinter as tk
        from tkinter import messagebox, ttk

        load_workstation()
        load_company_desktop()
        load_local_links()
        load_wan_settings()
        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.busy = False
        self.tunnel_busy = False
        self.mount_busy = False
        self.company_busy = False
        self.hidden = False
        self.power = "unknown"
        self.startup = startup
        self.root = tk.Tk()
        self.root.title(TITLE)
        self.root.attributes("-alpha", 0)
        self.root.configure(bg=BG)
        self.root.resizable(True, True)
        self.root.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        self._columns = 1
        self._layout_busy = False
        self._size_save_after = None
        self._ignore_configure = False
        if ICON_PATH.exists():
            try:
                self.root.iconbitmap(str(ICON_PATH))
            except tk.TclError:
                log("iconbitmap failed")

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(8, 2), borderwidth=0)
        style.configure("Primary.TButton", background=BLUE, foreground="#ffffff")
        style.map("Primary.TButton", background=[("pressed", BLUE_ACTIVE), ("active", BLUE_ACTIVE), ("disabled", "#c5ced8")])
        style.configure("Danger.TButton", background=RED, foreground="#ffffff")
        style.map("Danger.TButton", background=[("pressed", RED_ACTIVE), ("active", RED_ACTIVE), ("disabled", "#e5c4c4")])
        style.configure("Ghost.TButton", background=GHOST, foreground=TEXT)
        style.map("Ghost.TButton", background=[("pressed", "#e2e8f0"), ("active", "#e2e8f0"), ("disabled", "#f4f6f8")])

        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        title_row = tk.Frame(shell, bg=BG)
        title_row.pack(fill="x", padx=14, pady=(8, 0))
        tk.Label(title_row, text=TITLE, bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 16, "bold")).pack(side="left")
        self.order_btn = ttk.Button(title_row, text="顺序", style="Ghost.TButton", command=self.edit_section_order)
        self.order_btn.pack(side="right")
        self.company_btn = ttk.Button(title_row, text="添加公司电脑", style="Ghost.TButton", command=self.edit_company)
        self.company_btn.pack(side="right", padx=(0, 8))
        self.link_btn = ttk.Button(title_row, text="添加工作站", style="Ghost.TButton", command=self.edit_link)
        self.link_btn.pack(side="right", padx=(0, 8))
        self.subtitle = tk.Label(
            shell,
            text="",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self.subtitle.pack(fill="x", padx=14, pady=(2, 0))

        self.footer = tk.Frame(shell, bg=BG)
        self.footer.pack(side="bottom", fill="x", padx=14, pady=(0, 8))

        body_wrap = tk.Frame(shell, bg=BG)
        body_wrap.pack(fill="both", expand=True, padx=14, pady=6)
        self.scroll_canvas = tk.Canvas(body_wrap, bg=BG, highlightthickness=0, bd=0)
        self.scrollbar = self.ttk.Scrollbar(body_wrap, orient="vertical", command=self.scroll_canvas.yview)
        self.body = tk.Frame(self.scroll_canvas, bg=BG)
        self.col_left = tk.Frame(self.body, bg=BG)
        self.col_right = tk.Frame(self.body, bg=BG)
        self._body_window = self.scroll_canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.scroll_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda _event: self._sync_scrollregion())
        self.scroll_canvas.bind("<Configure>", self._on_scroll_canvas_configure)
        self.scroll_canvas.bind("<Enter>", lambda _event: self._bind_mousewheel(True))
        self.scroll_canvas.bind("<Leave>", lambda _event: self._bind_mousewheel(False))
        self.body.bind("<Enter>", lambda _event: self._bind_mousewheel(True))
        self.body.bind("<Leave>", lambda _event: self._bind_mousewheel(False))
        self._mousewheel_bound = False

        card = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.power_card = card
        card.pack(fill="x", pady=(6, 0))
        power_row = tk.Frame(card, bg=CARD)
        power_row.pack(fill="x")
        self.dot = tk.Canvas(power_row, width=14, height=14, bg=CARD, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self.oval = self.dot.create_oval(1, 1, 13, 13, fill=OFF, outline="")
        self.status = tk.Label(power_row, text="正在查看", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 13, "bold"))
        self.status.pack(side="left")
        self.detail = tk.Label(
            power_row,
            text="经 NAS 检查",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=280,
            justify="right",
        )
        self.detail.pack(side="right")

        actions = tk.Frame(self.body, bg=BG)
        self.actions = actions
        actions.pack(fill="x", pady=(6, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        self.on_btn = ttk.Button(actions, text="开机", style="Primary.TButton", command=self.turn_on)
        self.off_btn = ttk.Button(actions, text="关机", style="Danger.TButton", command=self.turn_off)
        self.rdp_btn = ttk.Button(actions, text="远程桌面", style="Ghost.TButton", command=self.remote_desktop)
        self.refresh_btn = ttk.Button(actions, text="重新检查", style="Ghost.TButton", command=self.refresh)
        self.on_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 4))
        self.off_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0), pady=(0, 4))
        self.rdp_btn.grid(row=1, column=0, sticky="ew", padx=(0, 4))
        self.refresh_btn.grid(row=1, column=1, sticky="ew", padx=(4, 0))

        local = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.local = local
        local.pack(fill="x", pady=(6, 0))
        local_head = tk.Frame(local, bg=CARD)
        local_head.pack(fill="x")
        tk.Label(local_head, text="这台笔记本", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        self.attach_btn = ttk.Button(local_head, text="添加挂接", style="Ghost.TButton", command=self.edit_attach)
        self.attach_btn.pack(side="right")
        self._local_oval: dict[str, tuple] = {}
        self._local_detail: dict[str, tk.Label] = {}
        self._share_rows: dict[str, tk.Frame] = {}
        self._tunnel_row = self._service_row(local, "tunnel", "笔记本隧道")
        self._frp_rows: dict[str, tk.Frame] = {}
        for key, title, _port in FRP_WATCHES:
            self._frp_rows[key] = self._service_row(local, key, title)
        self._wiki_row = self._service_row(local, "wiki", "LLM Wiki")
        local_actions = tk.Frame(local, bg=CARD)
        local_actions.pack(fill="x", pady=(4, 0))
        local_actions.columnconfigure(0, weight=1)
        local_actions.columnconfigure(1, weight=1)
        self.remount_btn = ttk.Button(local_actions, text="重新挂载", style="Ghost.TButton", command=self.remount_shares)
        self.wiki_btn = ttk.Button(local_actions, text="打开 LLM Wiki", style="Ghost.TButton", command=self.open_wiki)
        self.remount_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.wiki_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.remount_hint = tk.Label(
            local,
            text="重新挂载只拉起本机掉线的共享盘、主 FRP 和公司电脑 Orca FRP。笔记本和工作站隧道在别的电脑上，这里拉不了。",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
            wraplength=520,
            justify="left",
            anchor="w",
        )
        self.remount_hint.pack(fill="x", pady=(4, 0))
        vault = tk.Frame(local, bg=CARD)
        vault.pack(fill="x", pady=(6, 0))
        self.vault_dot = tk.Canvas(vault, width=12, height=12, bg=CARD, highlightthickness=0)
        self.vault_dot.pack(side="left", padx=(0, 8))
        self.vault_oval = self.vault_dot.create_oval(1, 1, 11, 11, fill=OFF, outline="")
        tk.Label(vault, text="密盘", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.vault_status = tk.Label(vault, text="正在查看", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 10))
        self.vault_status.pack(side="right")
        vault_actions = tk.Frame(local, bg=CARD)
        vault_actions.pack(fill="x", pady=(4, 0))
        vault_actions.columnconfigure(0, weight=1)
        vault_actions.columnconfigure(1, weight=1)
        self.vault_open_btn = ttk.Button(vault_actions, text="打开密盘", style="Primary.TButton", command=self.open_vault)
        self.vault_close_btn = ttk.Button(vault_actions, text="关闭密盘", style="Danger.TButton", command=self.close_vault)
        self.vault_open_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.vault_close_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.vault_create_btn = ttk.Button(
            vault_actions, text="创建密盘", style="Ghost.TButton", command=self.create_vault
        )
        self.vault_create_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        wechat = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.wechat_card = wechat
        wechat.pack(fill="x", pady=(6, 0))
        wechat_head = tk.Frame(wechat, bg=CARD)
        wechat_head.pack(fill="x")
        tk.Label(wechat_head, text="微信多开 · 自动保存", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(
            side="left"
        )
        self.wechat_status = tk.Label(
            wechat,
            text=wechat_last_save_summary(),
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=500,
            justify="left",
        )
        self.wechat_status.pack(anchor="w", pady=(2, 0))
        features = load_wechat_features()
        self.wechat_enable_var = tk.BooleanVar(value=wechat_save_enabled(features))
        self.wechat_enable = tk.Checkbutton(
            wechat,
            text="微信在线时按间隔自动保存登录配置",
            variable=self.wechat_enable_var,
            command=self._save_wechat_features_from_ui,
            bg=CARD,
            fg=TEXT,
            activebackground=CARD,
            activeforeground=TEXT,
            selectcolor="#ffffff",
            font=("Microsoft YaHei UI", 10),
        )
        self.wechat_enable.pack(anchor="w", pady=(4, 0))
        wechat_row = tk.Frame(wechat, bg=CARD)
        wechat_row.pack(fill="x", pady=(4, 0))
        tk.Label(wechat_row, text="间隔（分钟）", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.wechat_interval_var = tk.StringVar(value=str(wechat_save_interval_minutes(features)))
        self.wechat_interval = tk.Spinbox(
            wechat_row,
            from_=1,
            to=120,
            width=5,
            textvariable=self.wechat_interval_var,
            font=("Microsoft YaHei UI", 10),
            command=self._save_wechat_features_from_ui,
        )
        self.wechat_interval.pack(side="left", padx=(8, 0))
        self.wechat_interval.bind("<FocusOut>", lambda _event: self._save_wechat_features_from_ui())
        self.wechat_interval.bind("<Return>", lambda _event: self._save_wechat_features_from_ui())
        tk.Label(wechat, text="执行脚本", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(6, 0))
        script_row = tk.Frame(wechat, bg=CARD)
        script_row.pack(fill="x", pady=(2, 0))
        self.wechat_script_var = tk.StringVar(value=features.get("online_save_script") or default_wechat_save_script())
        self.wechat_script = tk.Entry(
            script_row,
            textvariable=self.wechat_script_var,
            bg="#f8fafc",
            fg=TEXT,
            relief="flat",
            font=("Consolas", 9),
        )
        self.wechat_script.pack(side="left", fill="x", expand=True, ipady=3)
        self.wechat_script.bind("<FocusOut>", lambda _event: self._save_wechat_features_from_ui())
        self.wechat_browse_btn = ttk.Button(script_row, text="浏览", style="Ghost.TButton", command=self._browse_wechat_script)
        self.wechat_browse_btn.pack(side="right", padx=(6, 0))
        wechat_actions = tk.Frame(wechat, bg=CARD)
        wechat_actions.pack(fill="x", pady=(6, 0))
        wechat_actions.columnconfigure(0, weight=1)
        wechat_actions.columnconfigure(1, weight=1)
        self.wechat_save_btn = ttk.Button(
            wechat_actions, text="保存设置", style="Ghost.TButton", command=self._save_wechat_features_from_ui
        )
        self.wechat_run_btn = ttk.Button(
            wechat_actions, text="立即保存一次", style="Primary.TButton", command=self._run_wechat_save_now
        )
        self.wechat_save_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.wechat_run_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._wechat_last_run = 0.0

        wan = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.wan_card = wan
        self._wan_visible = False
        wan.pack(fill="x", pady=(6, 0))
        wan_head = tk.Frame(wan, bg=CARD)
        wan_head.pack(fill="x")
        tk.Label(wan_head, text="出口线路", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        self.wan_status = tk.Label(wan_head, text="正在检查", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 10))
        self.wan_status.pack(side="right")
        wan_settings = load_wan_settings()
        self.wan_choice_var = tk.StringVar(value=wan_settings["choice"])
        self._wan_ready = False
        self._wan_busy = False
        self._wan_last_log = ""
        self._wan_radios: list[tk.Radiobutton] = []
        visible_choices = ("auto", *wan_lines()) if wan_configured() else WAN_CHOICES
        for choice in visible_choices:
            radio = tk.Radiobutton(
                wan,
                text=WAN_CHOICE_LABELS[choice],
                value=choice,
                variable=self.wan_choice_var,
                command=self._save_wan_choice,
                bg=CARD,
                fg=TEXT,
                activebackground=CARD,
                activeforeground=TEXT,
                selectcolor="#ffffff",
                font=("Microsoft YaHei UI", 10),
                anchor="w",
                state="disabled",
            )
            radio.pack(fill="x", pady=(4, 0))
            self._wan_radios.append(radio)
        self.wan_hint = tk.Label(
            wan,
            text="正在检查家里局域网",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=500,
            justify="left",
        )
        self.wan_hint.pack(anchor="w", pady=(4, 0))
        self._wan_ready = True

        company = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.company_card = company
        company.pack(fill="x", pady=(6, 0))
        company_head = tk.Frame(company, bg=CARD)
        company_head.pack(fill="x")
        self.company_dot = tk.Canvas(company_head, width=12, height=12, bg=CARD, highlightthickness=0)
        self.company_dot.pack(side="left", padx=(0, 8))
        self.company_oval = self.company_dot.create_oval(1, 1, 11, 11, fill=OFF, outline="")
        self.company_title = tk.Label(
            company_head, text="公司电脑远程桌面", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")
        )
        self.company_title.pack(side="left")
        self.company_status = tk.Label(company_head, text="正在检查", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10))
        self.company_status.pack(side="left", padx=(8, 0))
        self.company_edit_btn = ttk.Button(company_head, text="配置", style="Ghost.TButton", command=self.edit_company)
        self.company_edit_btn.pack(side="right")
        self.company_detail = tk.Label(
            company,
            text="",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
        )
        self.company_detail.pack(anchor="w", pady=(2, 0))
        company_actions = tk.Frame(company, bg=CARD)
        company_actions.pack(fill="x", pady=(4, 0))
        company_actions.columnconfigure(0, weight=1)
        company_actions.columnconfigure(1, weight=1)
        self.company_open_btn = ttk.Button(
            company_actions, text="打开远程桌面", style="Primary.TButton", command=self.open_company_desktop
        )
        self.company_check_btn = ttk.Button(
            company_actions, text="重新检查", style="Ghost.TButton", command=self.refresh_company_desktop
        )
        self.company_open_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.company_check_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        forward = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.forward_card = forward
        forward.pack(fill="x", pady=(6, 0))
        forward_head = tk.Frame(forward, bg=CARD)
        forward_head.pack(fill="x")
        self.forward_dot = tk.Canvas(forward_head, width=12, height=12, bg=CARD, highlightthickness=0)
        self.forward_dot.pack(side="left", padx=(0, 8))
        self.forward_oval = self.forward_dot.create_oval(1, 1, 11, 11, fill=OFF, outline="")
        tk.Label(forward_head, text="工作站远程桌面", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(
            side="left"
        )
        self.forward_status = tk.Label(forward_head, text="正在检查", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10))
        self.forward_status.pack(side="left", padx=(8, 0))
        self.forward_btn = ttk.Button(forward_head, text="更新", style="Ghost.TButton", command=self.update_forward)
        self.forward_btn.pack(side="right")
        self.forward_detail = tk.Label(
            forward,
            text="127.0.0.1:13389",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
        )
        self.forward_detail.pack(anchor="w", pady=(2, 0))

        tunnel = tk.Frame(self.body, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=6)
        self.tunnel_card = tunnel
        tunnel.pack(fill="x", pady=(6, 0))
        head = tk.Frame(tunnel, bg=CARD)
        head.pack(fill="x")
        self.tunnel_dot = tk.Canvas(head, width=12, height=12, bg=CARD, highlightthickness=0)
        self.tunnel_dot.pack(side="left", padx=(0, 8))
        self.tunnel_oval = self.tunnel_dot.create_oval(1, 1, 11, 11, fill=OFF, outline="")
        tk.Label(head, text="工作站隧道", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        self.tunnel_status = tk.Label(head, text="正在检查", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10))
        self.tunnel_status.pack(side="left", padx=(8, 0))
        self.tunnel_detail = tk.Label(head, text="", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 9))
        self.tunnel_detail.pack(side="right")
        self.tunnel_endpoint = tk.Label(
            tunnel,
            text="",
            bg=CARD,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
        )
        self.tunnel_endpoint.pack(anchor="w", pady=(2, 0))
        cmd_row = tk.Frame(tunnel, bg=CARD)
        cmd_row.pack(fill="x", pady=(4, 0))
        self.cmd_var = tk.StringVar(value="")
        cmd = tk.Entry(
            cmd_row,
            textvariable=self.cmd_var,
            readonlybackground="#f8fafc",
            fg=TEXT,
            relief="flat",
            font=("Consolas", 9),
            state="readonly",
        )
        cmd.pack(side="left", fill="x", expand=True, ipady=1)
        self.copy_btn = ttk.Button(cmd_row, text="复制", style="Ghost.TButton", command=self.copy_tunnel)
        self.copy_btn.pack(side="right", padx=(6, 0))

        boot = tk.Frame(self.footer, bg=BG)
        self.boot = boot
        boot.pack(fill="x", pady=(6, 0))
        self.startup_var = tk.BooleanVar(value=False)
        self._startup_ready = False
        self.startup_check = tk.Checkbutton(
            boot,
            text="开机启动",
            variable=self.startup_var,
            command=self._toggle_startup,
            bg=BG,
            fg=TEXT,
            activebackground=BG,
            activeforeground=TEXT,
            selectcolor="#ffffff",
            font=("Microsoft YaHei UI", 10),
            state="disabled",
        )
        self.startup_check.pack(side="left")
        self.startup_hint = tk.Label(boot, text="正在读取", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9))
        self.startup_hint.pack(side="right")

        boot_orca = tk.Frame(self.footer, bg=BG)
        self.boot_orca = boot_orca
        boot_orca.pack(fill="x", pady=(2, 0))
        boot_apps = load_boot_apps()
        self.boot_orca_var = tk.BooleanVar(value=bool(boot_apps.get("orca")))
        self._boot_orca_ready = True
        self.boot_orca_check = tk.Checkbutton(
            boot_orca,
            text="开机后拉起本机 Orca",
            variable=self.boot_orca_var,
            command=self._toggle_boot_orca,
            bg=BG,
            fg=TEXT,
            activebackground=BG,
            activeforeground=TEXT,
            selectcolor="#ffffff",
            font=("Microsoft YaHei UI", 10),
        )
        self.boot_orca_check.pack(side="left")
        self.boot_orca_hint = tk.Label(boot_orca, text="正在读取", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9))
        self.boot_orca_hint.pack(side="right")
        self.boot_orca_check.configure(state="disabled")
        self._boot_orca_ready = False

        update_row = tk.Frame(self.footer, bg=BG)
        self.update_row = update_row
        update_row.pack(fill="x", pady=(2, 0))
        tk.Label(update_row, text="版本更新", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(side="left")
        settings = load_update_settings()
        self.update_mode_var = tk.StringVar(value=settings["mode"])
        self._update_ready = False
        self._update_busy = False
        for mode, label in UPDATE_MODE_LABELS.items():
            tk.Radiobutton(
                update_row,
                text=label,
                value=mode,
                variable=self.update_mode_var,
                command=self._save_update_mode,
                bg=BG,
                fg=TEXT,
                activebackground=BG,
                activeforeground=TEXT,
                selectcolor="#ffffff",
                font=("Microsoft YaHei UI", 9),
            ).pack(side="left", padx=(8 if mode == "auto" else 4, 0))
        self.update_check_btn = ttk.Button(
            update_row, text="检查更新", style="Ghost.TButton", command=self.check_update_now
        )
        self.update_check_btn.pack(side="right")
        self.update_hint = tk.Label(
            update_row,
            text=f"当前 {app_version()}",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
        )
        self.update_hint.pack(side="right", padx=(0, 8))
        self._update_ready = True

        load_section_order()
        self._apply_workstation(refit=False)
        self._apply_company(refit=False)
        self._apply_local(refit=False)
        self._sync_vault_buttons(vault_configured(), refit=False)
        self._layout_sections(refit=False)
        self._fit_window(move=True)
        self.root.update()
        self.root.bind("<Configure>", self._on_root_configure)
        if startup:
            self.root.withdraw()
            self.hidden = True
        self.root.attributes("-alpha", 1)
        self.allow_tray_hide = startup
        self.show_requested = False
        if not startup:
            self.root.after(800, self._allow_tray_hide)

        self.tray = TrayIcon(self.show_window, self.quit_app)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.root.bind("<Unmap>", self._on_unmap)
        self.forward_stop = False
        self.local_stop = threading.Event()
        self.root.after(200, self._startup_refresh)
        self.root.after(20000, self.tick_tunnel)
        self.root.after(150, self._pump_tray)
        self.root.after(400, self._watch_window_state)
        self.root.after(400, self._paint_local)
        self.root.after(300, self._load_startup)
        self.root.after(500, self._ensure_boot_apps)
        self.root.after(2500, self._maybe_auto_update)
        self.root.after(15000, self._tick_wechat_save)
        self.root.after(250, self._refresh_wan)
        self.root.after(20000, self._tick_wan)
        threading.Thread(target=self._forward_keeper, daemon=True).start()
        threading.Thread(target=laptop_reverse_loop, args=(self.local_stop,), daemon=True).start()
        threading.Thread(target=frp_watch_loop, args=(self.local_stop,), daemon=True).start()
        threading.Thread(target=llm_wiki_loop, args=(self.local_stop,), daemon=True).start()
        threading.Thread(target=self._mount_once, daemon=True).start()
        threading.Thread(target=share_watch_loop, args=(self.local_stop,), daemon=True).start()

    def _service_row(self, parent, key: str, title: str):
        row = self.tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=(2, 0))
        dot = self.tk.Canvas(row, width=12, height=12, bg=CARD, highlightthickness=0)
        dot.pack(side="left", padx=(0, 8))
        oval = dot.create_oval(1, 1, 11, 11, fill=OFF, outline="")
        title_label = self.tk.Label(row, text=title, anchor="w", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10))
        title_label.pack(side="left")
        detail = self.tk.Label(row, text="正在准备", anchor="e", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 10))
        detail.pack(side="right")
        self._local_oval[key] = (dot, oval)
        self._local_detail[key] = detail
        row.title_label = title_label
        return row

    def _on_scroll_canvas_configure(self, event) -> None:
        self.scroll_canvas.itemconfigure(self._body_window, width=max(1, event.width))
        self._sync_scrollregion()

    def _sync_scrollregion(self) -> None:
        self.root.update_idletasks()
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

    def _bind_mousewheel(self, enabled: bool) -> None:
        if enabled and not self._mousewheel_bound:
            self.root.bind_all("<MouseWheel>", self._on_mousewheel)
            self._mousewheel_bound = True
        elif not enabled and self._mousewheel_bound:
            self.root.unbind_all("<MouseWheel>")
            self._mousewheel_bound = False

    def _on_mousewheel(self, event) -> None:
        if not self.root.winfo_exists():
            return
        self.scroll_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _section_widgets(self, key: str) -> list:
        if key == "workstation":
            return [self.power_card, self.actions] if workstation().enabled else []
        if key == "local":
            return [self.local]
        if key == "wan":
            return [self.wan_card] if self._wan_visible else []
        if key == "company":
            return [self.company_card] if company_desktop().enabled else []
        if key == "wechat":
            return [self.wechat_card]
        if key == "forward":
            return [self.forward_card] if workstation().enabled else []
        if key == "tunnel":
            return [self.tunnel_card] if workstation().enabled else []
        if key == "boot":
            return []
        return []

    def _visible_section_units(self) -> list[list]:
        units: list[list] = []
        for key in section_order():
            widgets = self._section_widgets(key)
            if widgets:
                units.append(widgets)
        return units

    def _current_window_width(self) -> int:
        try:
            width = int(self.root.winfo_width())
        except self.tk.TclError:
            width = 0
        if width < 100:
            try:
                width = int(self.root.winfo_reqwidth())
            except self.tk.TclError:
                width = DEFAULT_WINDOW_WIDTH
        return width

    def _want_two_columns(self) -> bool:
        return self._current_window_width() >= TWO_COLUMN_WIDTH

    def _update_wraplengths(self) -> None:
        width = self._current_window_width()
        if self._columns == 2:
            wrap = max(220, (width // 2) - 80)
        else:
            wrap = max(280, width - 80)
        try:
            self.wechat_status.configure(wraplength=wrap)
            self.wan_hint.configure(wraplength=wrap)
            self.detail.configure(wraplength=max(180, wrap // 2))
        except self.tk.TclError:
            pass

    def _layout_sections(self, refit: bool) -> None:
        if self._layout_busy:
            return
        self._layout_busy = True
        try:
            for widget in (
                self.power_card,
                self.actions,
                self.local,
                self.wan_card,
                self.company_card,
                self.wechat_card,
                self.forward_card,
                self.tunnel_card,
                self.col_left,
                self.col_right,
            ):
                widget.pack_forget()
            units = self._visible_section_units()
            two = self._want_two_columns()
            self._columns = 2 if two else 1
            if two:
                self.col_left.pack(side="left", fill="both", expand=True, padx=(0, 6))
                self.col_right.pack(side="left", fill="both", expand=True, padx=(6, 0))
                mid = (len(units) + 1) // 2
                for index, widgets in enumerate(units):
                    parent = self.col_left if index < mid else self.col_right
                    for widget in widgets:
                        widget.pack(in_=parent, fill="x", pady=(6, 0))
            else:
                for widgets in units:
                    for widget in widgets:
                        widget.pack(in_=self.body, fill="x", pady=(6, 0))
            self._update_wraplengths()
            self.root.after_idle(self._sync_scrollregion)
            if refit:
                self._fit_window(False)
        finally:
            self._layout_busy = False

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root or self._ignore_configure:
            return
        want = 2 if self._want_two_columns() else 1
        if want != self._columns:
            self._layout_sections(False)
        else:
            self._update_wraplengths()
            self.root.after_idle(self._sync_scrollregion)
        if self._size_save_after is not None:
            try:
                self.root.after_cancel(self._size_save_after)
            except self.tk.TclError:
                pass
        self._size_save_after = self.root.after(500, self._persist_window_size)

    def _persist_window_size(self) -> None:
        self._size_save_after = None
        if not self.root.winfo_exists() or self.hidden:
            return
        width = max(MIN_WINDOW_WIDTH, int(self.root.winfo_width()))
        height = max(MIN_WINDOW_HEIGHT, int(self.root.winfo_height()))
        if width < 120 or height < 120:
            return
        current = window_size()
        if (width, height) == current:
            return
        try:
            save_window_size(width, height)
        except OSError:
            log(traceback.format_exc())

    def _fit_window(self, move: bool) -> None:
        self.root.update_idletasks()
        self._sync_scrollregion()
        area = ctypes.wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)
        avail_w = max(MIN_WINDOW_WIDTH, area.right - area.left - 40)
        avail_h = max(MIN_WINDOW_HEIGHT, area.bottom - area.top - 16)
        saved_w, saved_h = window_size()
        width = min(avail_w, max(MIN_WINDOW_WIDTH, saved_w))
        height = min(avail_h, max(MIN_WINDOW_HEIGHT, saved_h))
        if not move:
            self.root.after_idle(self._sync_scrollregion)
            return
        x = area.left + 80
        y = area.top + 8
        if x + width > area.right - 8:
            x = max(area.left, area.right - width - 8)
        if y + height > area.bottom - 8:
            y = max(area.top, area.bottom - height - 8)
        self._ignore_configure = True
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.after(200, self._release_configure_guard)
        self.root.after_idle(self._sync_scrollregion)
        log(f"window {width}x{height} body {self.body.winfo_reqwidth()}x{self.body.winfo_reqheight()} work {area.bottom - area.top}")

    def _release_configure_guard(self) -> None:
        self._ignore_configure = False
        want = 2 if self._want_two_columns() else 1
        if want != self._columns:
            self._layout_sections(False)

    def _apply_workstation(self, refit: bool) -> None:
        ws = workstation()
        on = ws.enabled
        self.link_btn.configure(text="工作站连接" if on else "添加工作站")
        if on:
            self.subtitle.configure(text=ws.heading)
            self.tunnel_endpoint.configure(text=f"{ws.host}:{ws.port}   {ws.user}")
            self.cmd_var.set(ws.tunnel_command)
            self.forward_detail.configure(text=f"127.0.0.1:{ws.rdp_port}")
        else:
            self.subtitle.configure(text="点右上角添加工作站。开关机还需要本机的 SSH 配置和私钥。")
            tray = getattr(self, "tray", None)
            if tray is not None:
                try:
                    tray.set_tip(TITLE)
                except Exception:
                    log(traceback.format_exc())
        self._apply_company(False)
        self._layout_sections(refit)

    def _apply_company(self, refit: bool) -> None:
        desktop = company_desktop()
        on = desktop.enabled
        self.company_btn.configure(text="公司电脑" if on else "添加公司电脑")
        if on:
            self.company_title.configure(text=desktop.heading)
            self.company_detail.configure(text=f"{desktop.target}   {desktop.user}")
            self.refresh_company_desktop()
        if refit:
            self._layout_sections(True)

    def edit_company(self) -> None:
        tk = self.tk
        desktop = company_desktop()
        win = tk.Toplevel(self.root)
        win.title("公司电脑远程桌面")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="主机、远程桌面端口、用户都填写后才显示。直接连公网地址，不经本机 SSH 转发。",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=360,
            justify="left",
        ).pack(anchor="w")
        fields: dict[str, object] = {}
        specs = (
            ("name", "名称", desktop.name if desktop.enabled else "公司电脑"),
            ("pc_name", "电脑名", desktop.pc_name if desktop.enabled else ""),
            ("host", "主机", desktop.host),
            ("rdp_port", "端口", str(desktop.rdp_port or "") if desktop.enabled else "13389"),
            ("user", "用户", desktop.user),
        )
        for key, label, value in specs:
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x", pady=(8, 0))
            tk.Label(
                row,
                text=label,
                width=8,
                anchor="w",
                bg=BG,
                fg=TEXT,
                font=("Microsoft YaHei UI", 10),
            ).pack(side="left")
            var = tk.StringVar(value=value)
            tk.Entry(row, textvariable=var, font=("Microsoft YaHei UI", 10), relief="solid", bd=1).pack(
                side="left", fill="x", expand=True, ipady=2
            )
            fields[key] = var
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(14, 0))
        self.ttk.Button(
            buttons, text="保存", style="Primary.TButton", command=lambda: self._save_company(win, fields)
        ).pack(side="right")
        self.ttk.Button(buttons, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, 8))
        if desktop.enabled:
            self.ttk.Button(
                buttons, text="清除", style="Danger.TButton", command=lambda: self._clear_company(win)
            ).pack(side="left")
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 48}+{self.root.winfo_rooty() + 48}")

    def _save_company(self, win, fields) -> None:
        name = fields["name"].get().strip()
        pc_name = fields["pc_name"].get().strip()
        host = fields["host"].get().strip()
        user = fields["user"].get().strip()
        port_text = fields["rdp_port"].get().strip()
        if not host and not user and not port_text and not pc_name and not name:
            self._clear_company(win)
            return
        if not host or not user or not port_text:
            self.messagebox.showerror(TITLE, "要显示公司电脑远程桌面，主机、端口和用户需要一起填。", parent=win)
            return
        try:
            rdp_port = int(port_text)
        except ValueError:
            self.messagebox.showerror(TITLE, "端口要填数字。", parent=win)
            return
        if not 1 <= rdp_port <= 65535:
            self.messagebox.showerror(TITLE, "端口要在 1 到 65535 之间。", parent=win)
            return
        save_company_desktop(
            CompanyDesktop(
                name=name or "公司电脑",
                pc_name=pc_name,
                host=host,
                rdp_port=rdp_port,
                user=user,
            )
        )
        win.destroy()
        self._apply_company(refit=True)

    def _clear_company(self, win) -> None:
        if company_desktop().enabled and not self.messagebox.askyesno(
            TITLE,
            "清除后不再显示公司电脑远程桌面。",
            parent=win,
        ):
            return
        save_company_desktop(CompanyDesktop())
        win.destroy()
        self._apply_company(refit=True)

    def edit_section_order(self) -> None:
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.title("区块顺序")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="调整窗口里各区块的上下顺序。没配置的区块即使排在前面也不会显示。",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=320,
            justify="left",
        ).pack(anchor="w")
        order = section_order()
        list_var = tk.StringVar(value=[SECTION_LABELS[key] for key in order])
        listbox = tk.Listbox(
            body,
            listvariable=list_var,
            height=len(SECTION_LABELS),
            font=("Microsoft YaHei UI", 10),
            activestyle="dotbox",
            selectmode="browse",
            relief="solid",
            bd=1,
        )
        listbox.pack(fill="x", pady=(10, 0))
        if order:
            listbox.selection_set(0)

        def current_keys() -> list[str]:
            labels = list(listbox.get(0, "end"))
            reverse = {label: key for key, label in SECTION_LABELS.items()}
            return [reverse[label] for label in labels if label in reverse]

        def move(delta: int) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            index = int(selection[0])
            target = index + delta
            if target < 0 or target >= listbox.size():
                return
            text = listbox.get(index)
            listbox.delete(index)
            listbox.insert(target, text)
            listbox.selection_clear(0, "end")
            listbox.selection_set(target)
            listbox.activate(target)

        def save() -> None:
            save_section_order(current_keys())
            win.destroy()
            self._layout_sections(True)

        def reset() -> None:
            listbox.delete(0, "end")
            for key in DEFAULT_SECTION_ORDER:
                listbox.insert("end", SECTION_LABELS[key])
            listbox.selection_set(0)

        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(12, 0))
        self.ttk.Button(buttons, text="上移", style="Ghost.TButton", command=lambda: move(-1)).pack(side="left")
        self.ttk.Button(buttons, text="下移", style="Ghost.TButton", command=lambda: move(1)).pack(
            side="left", padx=(8, 0)
        )
        self.ttk.Button(buttons, text="恢复默认", style="Ghost.TButton", command=reset).pack(side="left", padx=(8, 0))
        self.ttk.Button(buttons, text="保存", style="Primary.TButton", command=save).pack(side="right")
        self.ttk.Button(buttons, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, 8))
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 48}+{self.root.winfo_rooty() + 48}")

    def set_company_view(self, state: str, note: str = "") -> None:
        if not self.root.winfo_exists():
            return
        desktop = company_desktop()
        views = {
            "up": ("可连接", ON),
            "busy": ("正在检查", BUSY),
            "down": ("不通", BAD),
            "off": ("未配置", OFF),
        }
        title, color = views.get(state, views["down"])
        self.company_dot.itemconfigure(self.company_oval, fill=color)
        self.company_status.configure(text=title)
        if note:
            self.company_detail.configure(text=note)
        elif desktop.enabled:
            self.company_detail.configure(text=f"{desktop.target}   {desktop.user}")

    def refresh_company_desktop(self) -> None:
        if not company_desktop().enabled:
            return
        self.set_company_view("busy", "正在检查公网端口")
        threading.Thread(target=self._refresh_company_job, daemon=True).start()

    def _refresh_company_job(self) -> None:
        try:
            state = company_rdp_health()
            note = ""
            if state == "down":
                self.ui(lambda: self.set_company_view("busy", "正在更新放行地址"))
                try:
                    allow_company_rdp()
                    state = wait_company_rdp()
                except Exception as exc:
                    log(traceback.format_exc())
                    state, note = "down", f"放行地址没更新：{exc}"
            if state == "down" and not note:
                note = f"{company_desktop().target} 不通。电脑关机、睡眠或断网时会这样。"
            elif state == "up":
                note = f"{company_desktop().target}   {company_desktop().user}"
        except Exception:
            log(traceback.format_exc())
            state, note = "down", "检查失败"
        self.ui(lambda state=state, note=note: self.set_company_view(state, note))

    def open_company_desktop(self) -> None:
        if not company_desktop().enabled or self.company_busy:
            return
        self.company_busy = True
        self.company_open_btn.configure(state="disabled")
        self.set_company_view("busy", "正在打开远程桌面")
        threading.Thread(target=self._open_company_job, daemon=True).start()

    def _open_company_job(self) -> None:
        try:
            self.ui(lambda: self.set_company_view("busy", "正在更新放行地址"))
            allow_company_rdp()
            state = wait_company_rdp()
            if state != "up":
                self.ui(
                    lambda: self.set_company_view(
                        "down",
                        f"{company_desktop().target} 不通。电脑关机、睡眠或断网时会这样。",
                    )
                )
                self.ui(
                    lambda: self.messagebox.showerror(
                        TITLE,
                        "公司电脑远程桌面端口不通。\n放行地址已按当前网络更新过。\n再确认那台电脑开着并已联网。",
                        parent=self.root,
                    )
                )
                return
            open_company_mstsc()
            self.ui(
                lambda: self.set_company_view(
                    "up",
                    f"已打开 {company_desktop().target}，登录用 {company_desktop().user}",
                )
            )
        except Exception as exc:
            log(traceback.format_exc())
            self.ui(lambda: self.set_company_view("down", "打开失败"))
            self.ui(lambda exc=exc: self.messagebox.showerror(TITLE, f"打开公司电脑远程桌面失败。\n{exc}", parent=self.root))
        finally:
            self.company_busy = False
            self.ui(lambda: self.company_open_btn.configure(state="normal"))

    def edit_link(self) -> None:
        tk = self.tk
        ws = workstation()
        win = tk.Toplevel(self.root)
        win.title("工作站连接")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="主机、端口、用户都填写后，才显示开机、远程桌面和工作站隧道。留空则不显示。",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=320,
            justify="left",
        ).pack(anchor="w")
        fields: dict[str, object] = {}
        specs = (
            ("name", "名称", ws.name if ws.enabled else ""),
            ("pc_name", "电脑名", ws.pc_name if ws.enabled else ""),
            ("host", "主机", ws.host),
            ("port", "端口", str(ws.port or "")),
            ("user", "用户", ws.user),
        )
        for key, label, value in specs:
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x", pady=(8, 0))
            tk.Label(
                row,
                text=label,
                width=8,
                anchor="w",
                bg=BG,
                fg=TEXT,
                font=("Microsoft YaHei UI", 10),
            ).pack(side="left")
            var = tk.StringVar(value=value)
            tk.Entry(row, textvariable=var, font=("Microsoft YaHei UI", 10), relief="solid", bd=1).pack(
                side="left", fill="x", expand=True, ipady=2
            )
            fields[key] = var
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(14, 0))
        self.ttk.Button(buttons, text="保存", style="Primary.TButton", command=lambda: self._save_link(win, fields)).pack(side="right")
        self.ttk.Button(buttons, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, 8))
        if ws.enabled:
            self.ttk.Button(buttons, text="清除", style="Danger.TButton", command=lambda: self._clear_link(win)).pack(side="left")
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 48}+{self.root.winfo_rooty() + 48}")

    def _save_link(self, win, fields) -> None:
        name = fields["name"].get().strip()
        pc_name = fields["pc_name"].get().strip()
        host = fields["host"].get().strip()
        user = fields["user"].get().strip()
        port_text = fields["port"].get().strip()
        if not host and not user and not port_text and not pc_name and not name:
            self._clear_link(win)
            return
        if not host or not user or not port_text:
            self.messagebox.showerror(TITLE, "要显示工作站，主机、端口和用户需要一起填。", parent=win)
            return
        try:
            port = int(port_text)
        except ValueError:
            self.messagebox.showerror(TITLE, "端口要填数字。", parent=win)
            return
        if not 1 <= port <= 65535:
            self.messagebox.showerror(TITLE, "端口要在 1 到 65535 之间。", parent=win)
            return
        old = workstation()
        save_workstation(
            Workstation(
                name=name or "工作站",
                pc_name=pc_name,
                host=host,
                port=port,
                user=user,
                ssh_host=old.ssh_host or "yellowcow",
                rdp_port=old.rdp_port or 13389,
                rdp_remote=old.rdp_remote or 23389,
                reverse_port=old.reverse_port or 22423,
                power_command=old.power_command or "",
            )
        )
        win.destroy()
        self._after_link_change()

    def _clear_link(self, win) -> None:
        if workstation().enabled and not self.messagebox.askyesno(
            TITLE,
            "清除后不再显示开机、远程桌面和隧道。",
            parent=win,
        ):
            return
        mark = workstation().rdp_mark
        port = workstation().rdp_port
        save_workstation(Workstation())
        threading.Thread(target=_stop_rdp_forward, args=(mark, port), daemon=True).start()
        win.destroy()
        self._after_link_change()

    def _after_link_change(self) -> None:
        self._apply_workstation(refit=True)
        if workstation().enabled:
            self.refresh()
            self.update_forward()

    def _startup_refresh(self) -> None:
        if workstation().enabled:
            self.refresh()

    def _ensure_share_rows(self, links: LocalLinks) -> None:
        wanted = {share.key: share for share in links.shares}
        for key in list(self._share_rows):
            if key in wanted:
                continue
            row = self._share_rows.pop(key)
            row.pack_forget()
            row.destroy()
            self._local_oval.pop(key, None)
            self._local_detail.pop(key, None)
        for share in links.shares:
            row = self._share_rows.get(share.key)
            if row is None:
                row = self._service_row(self.local, share.key, share.title)
                row.pack_forget()
                self._share_rows[share.key] = row
            else:
                row.title_label.configure(text=share.title)

    def _apply_local(self, refit: bool) -> None:
        links = local_links()
        self._ensure_share_rows(links)
        self._tunnel_row.pack_forget()
        for row in self._frp_rows.values():
            row.pack_forget()
        for row in self._share_rows.values():
            row.pack_forget()
        if links.shares:
            self.remount_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        else:
            self.remount_btn.grid_remove()
        anchor = self._wiki_row
        for share in reversed(links.shares):
            row = self._share_rows[share.key]
            row.pack(fill="x", pady=(2, 0), before=anchor)
            anchor = row
        for key, _title, _port in reversed(FRP_WATCHES):
            row = self._frp_rows[key]
            row.pack(fill="x", pady=(2, 0), before=anchor)
            anchor = row
        if links.tunnel.enabled:
            self._tunnel_row.title_label.configure(text=links.tunnel.row_title)
            self._tunnel_row.pack(fill="x", pady=(2, 0), before=anchor)
        self.attach_btn.configure(text="挂接设置" if links.attached else "添加挂接")
        self.root.after_idle(self._sync_scrollregion)
        if refit:
            self._fit_window(False)

    def edit_attach(self) -> None:
        tk = self.tk
        from tkinter import filedialog

        links = local_links()
        win = tk.Toplevel(self.root)
        win.title("挂接")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="隧道和共享盘填好后才会显示，并在开机登录后自动挂上。留空则不启动。",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=420,
            justify="left",
        ).pack(anchor="w")
        tk.Label(
            body,
            text=f"{links.tunnel.row_title} · {links.tunnel.kind_label}",
            bg=BG,
            fg=TEXT,
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w", pady=(10, 0))
        tunnel_vars = {
            "ssh_host": tk.StringVar(value=links.tunnel.ssh_host if links.tunnel.enabled else ""),
            "reverse_port": tk.StringVar(value=str(links.tunnel.reverse_port or "") if links.tunnel.enabled else ""),
            "check_host": tk.StringVar(value=links.tunnel.check_host if links.tunnel.enabled else ""),
        }
        for key, label in (("ssh_host", "SSH 别名"), ("reverse_port", "反向端口"), ("check_host", "检查主机")):
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x", pady=(6, 0))
            tk.Label(row, text=label, width=10, anchor="w", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(side="left")
            tk.Entry(row, textvariable=tunnel_vars[key], font=("Microsoft YaHei UI", 10), relief="solid", bd=1).pack(
                side="left", fill="x", expand=True, ipady=2
            )
        tk.Label(body, text="共享盘", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", pady=(12, 0))
        share_box = tk.Frame(body, bg=BG)
        share_box.pack(fill="x")
        share_rows: list[dict[str, object]] = []

        def add_share(share: ShareLink | None = None) -> None:
            block = tk.Frame(share_box, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=8, pady=6)
            block.pack(fill="x", pady=(6, 0))
            fields = {
                "title": tk.StringVar(value="" if share is None else share.title),
                "letter": tk.StringVar(value="" if share is None else share.letter),
                "script": tk.StringVar(value="" if share is None else share.script),
                "remote_prefix": tk.StringVar(value="" if share is None else share.remote_prefix),
                "wan_match": "" if share is None else share.wan_match,
                "offline_text": "" if share is None else share.offline_text,
                "key": "" if share is None else share.key,
            }
            entry: dict[str, object] = {"fields": fields, "block": block}
            specs = (
                ("title", "名称"),
                ("letter", "盘符"),
                ("script", "脚本"),
                ("remote_prefix", "远程路径"),
            )
            for key, label in specs:
                row = tk.Frame(block, bg=CARD)
                row.pack(fill="x", pady=(4, 0))
                tk.Label(row, text=label, width=10, anchor="w", bg=CARD, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(side="left")
                tk.Entry(row, textvariable=fields[key], font=("Microsoft YaHei UI", 10), relief="solid", bd=1).pack(
                    side="left", fill="x", expand=True, ipady=2
                )
                if key == "script":
                    def browse(var=fields[key]) -> None:
                        picked = filedialog.askopenfilename(
                            parent=win,
                            title="挂载脚本",
                            filetypes=[("PowerShell", "*.ps1"), ("全部", "*.*")],
                        )
                        if picked:
                            var.set(picked)

                    self.ttk.Button(row, text="浏览", style="Ghost.TButton", command=browse).pack(side="right", padx=(6, 0))

            def remove(item=entry) -> None:
                item["block"].destroy()
                share_rows.remove(item)

            self.ttk.Button(block, text="去掉", style="Ghost.TButton", command=remove).pack(anchor="e", pady=(4, 0))
            share_rows.append(entry)

        for share in links.shares:
            add_share(share)
        self.ttk.Button(body, text="添加共享盘", style="Ghost.TButton", command=lambda: add_share(None)).pack(anchor="w", pady=(8, 0))
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(14, 0))
        self.ttk.Button(buttons, text="保存", style="Primary.TButton", command=lambda: self._save_attach(win, tunnel_vars, share_rows)).pack(side="right")
        self.ttk.Button(buttons, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, 8))
        if links.attached:
            self.ttk.Button(buttons, text="清除", style="Danger.TButton", command=lambda: self._clear_attach(win)).pack(side="left")
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 36}+{max(24, self.root.winfo_rooty() - 20)}")

    def _save_attach(self, win, tunnel_vars, share_rows) -> None:
        ssh_host = tunnel_vars["ssh_host"].get().strip()
        port_text = tunnel_vars["reverse_port"].get().strip()
        check_host = tunnel_vars["check_host"].get().strip()
        if not ssh_host and not port_text and not check_host:
            tunnel = TunnelLink()
        elif not ssh_host or not port_text or not check_host:
            self.messagebox.showerror(TITLE, "隧道的 SSH 别名、反向端口、检查主机要一起填，或者全部留空。", parent=win)
            return
        else:
            try:
                reverse_port = int(port_text)
            except ValueError:
                self.messagebox.showerror(TITLE, "反向端口要填数字。", parent=win)
                return
            if not 1 <= reverse_port <= 65535:
                self.messagebox.showerror(TITLE, "反向端口要在 1 到 65535 之间。", parent=win)
                return
            tunnel = TunnelLink(
                ssh_host=ssh_host,
                reverse_port=reverse_port,
                check_host=check_host,
                provider=local_links().tunnel.provider,
            )
        shares: list[ShareLink] = []
        seen: set[str] = set()
        for item in share_rows:
            if not item["block"].winfo_exists():
                continue
            fields = item["fields"]
            title = fields["title"].get().strip()
            letter = _normalize_letter(fields["letter"].get())
            script = fields["script"].get().strip().strip('"')
            remote_prefix = fields["remote_prefix"].get().strip()
            if not title and not fields["letter"].get().strip() and not script and not remote_prefix:
                continue
            if not title or not letter or not script:
                self.messagebox.showerror(TITLE, "共享盘的名称、盘符、脚本要一起填。盘符写成 Z: 这样。", parent=win)
                return
            key = str(fields["key"] or letter[0].lower())
            if key in seen or letter in {share.letter for share in shares}:
                self.messagebox.showerror(TITLE, f"{letter} 重复了。", parent=win)
                return
            seen.add(key)
            old = next((item for item in local_links().shares if item.key == key), None)
            shares.append(
                ShareLink(
                    key=key,
                    title=title,
                    letter=letter,
                    script=script,
                    lan_host=(old.lan_host if old else "") or _parse_host_from_prefix(remote_prefix),
                    lan_share=(old.lan_share if old else "") or title,
                    lan_user=(old.lan_user if old else "") or "admin",
                    rclone_remote=old.rclone_remote if old else "",
                    volume_name=(old.volume_name if old else "") or title,
                    marker_name=old.marker_name if old else "",
                    app_folder=(old.app_folder if old else "") or "功能管理",
                    remote_prefix=remote_prefix or (old.remote_prefix if old else ""),
                    wan_match=str(fields["wan_match"] or "") or (old.wan_match if old else ""),
                    offline_text=str(fields["offline_text"] or "") or (old.offline_text if old else ""),
                )
            )
        save_local_links(
            LocalLinks(tunnel=tunnel, shares=tuple(shares), rdps=local_links().rdps)
        )
        win.destroy()
        self._after_attach_change()

    def _clear_attach(self, win) -> None:
        if not self.messagebox.askyesno(TITLE, "清除后不再自动连接隧道和共享盘。已经挂上的盘不会立刻卸掉。", parent=win):
            return
        save_local_links(LocalLinks())
        stop_laptop_reverse()
        win.destroy()
        self._after_attach_change()

    def _after_attach_change(self) -> None:
        self._apply_local(refit=True)
        links = local_links()
        if not links.tunnel.enabled:
            stop_laptop_reverse()
        if links.shares:
            self.remount_shares()
        if links.attached:
            threading.Thread(target=self._ensure_boot, daemon=True).start()

    def _ensure_boot(self) -> None:
        note = ""
        try:
            if startup_task_state() != "on":
                set_startup_task(True)
            state = startup_task_state()
        except Exception:
            log(traceback.format_exc())
            state = "missing"
            note = "开机启动没打开"
        self.ui(lambda state=state, note=note: self._show_startup(state, note))

    def set_view(self, power: str, title: str, detail: str) -> None:
        colors = {"on": ON, "off": OFF, "busy": BUSY, "bad": BAD, "unknown": OFF}
        self.power = power
        self.dot.itemconfigure(self.oval, fill=colors.get(power, OFF))
        self.status.configure(text=title)
        self.detail.configure(text=detail)

    def set_tunnel(self, state: str, title: str, detail: str) -> None:
        colors = {"on": ON, "off": OFF, "busy": BUSY, "bad": BAD}
        self.tunnel_dot.itemconfigure(self.tunnel_oval, fill=colors.get(state, OFF))
        self.tunnel_status.configure(text=title)
        self.tunnel_detail.configure(text=detail)
        tip = "工作站隧道" + title
        try:
            self.tray.set_tip(tip)
        except Exception:
            log(traceback.format_exc())

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.on_btn, self.off_btn, self.rdp_btn, self.refresh_btn):
            button.configure(state=state)

    def start(self, work) -> None:
        if self.busy:
            return
        self.set_busy(True)
        threading.Thread(target=self._guard, args=(work,), daemon=True).start()

    def _guard(self, work) -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001
            log(traceback.format_exc())
            self.ui(lambda: self.set_view("bad", "没完成", str(exc)))
        finally:
            self.ui(lambda: self.set_busy(False))

    def ui(self, func) -> None:
        self.root.after(0, func)

    def _pump_tray(self) -> None:
        try:
            self.tray.pump()
        except Exception:
            log(traceback.format_exc())
        if self.root.winfo_exists():
            self.root.after(150, self._pump_tray)

    def _allow_tray_hide(self) -> None:
        self.allow_tray_hide = True

    def _watch_window_state(self) -> None:
        try:
            if SHOW_FLAG.exists():
                try:
                    SHOW_FLAG.unlink()
                except OSError:
                    pass
                self._present()
            if self.show_requested:
                self.show_requested = False
                self._present()
            elif self.allow_tray_hide and not self.hidden and str(self.root.state()) == "iconic":
                self.hide_to_tray()
        except self.tk.TclError:
            return
        if self.root.winfo_exists():
            self.root.after(200, self._watch_window_state)

    def _on_unmap(self, event) -> None:
        if event.widget is not self.root or self.hidden or not self.allow_tray_hide:
            return
        if str(self.root.state()) == "iconic":
            self.root.after(0, self.hide_to_tray)

    def hide_to_tray(self) -> None:
        if self.hidden or not self.allow_tray_hide:
            return
        log("hide to tray")
        self.hidden = True
        self.root.withdraw()

    def show_window(self) -> None:
        self.show_requested = True

    def _present(self) -> None:
        log("show window")
        self.hidden = False
        self.root.deiconify()
        self.root.state("normal")
        self.root.attributes("-alpha", 1)
        try:
            self.root.geometry(self.root.geometry())
        except self.tk.TclError:
            pass
        self.root.lift()
        try:
            self.root.focus_force()
        except self.tk.TclError:
            pass
        self._refresh_wan()

    def quit_app(self) -> None:
        self.root.after(0, self._quit)

    def _quit(self) -> None:
        self.forward_stop = True
        self.local_stop.set()
        stop_laptop_reverse()
        self._bind_mousewheel(False)
        log("quit from tray")
        try:
            self.tray.remove()
        except Exception:
            log(traceback.format_exc())
        self.root.destroy()

    def set_forward(self, state: str) -> None:
        if not self.root.winfo_exists():
            return
        port_text = f"127.0.0.1:{workstation().rdp_port}"
        views = {
            "up": ("已挂上", port_text, ON),
            "starting": ("正在挂接", "正在重连阿里云", BUSY),
            "down": ("未挂上", "点更新，或等它自动重挂", BAD),
        }
        title, detail, color = views.get(state, views["down"])
        self.forward_dot.itemconfigure(self.forward_oval, fill=color)
        self.forward_status.configure(text=title)
        self.forward_detail.configure(text=detail)

    def update_forward(self) -> None:
        if not workstation().enabled:
            return
        self.set_forward("starting")
        threading.Thread(target=self._update_forward_job, daemon=True).start()

    def _update_forward_job(self) -> None:
        try:
            state = update_rdp_forward(force=True)
        except Exception:
            log(traceback.format_exc())
            state = "down"
        self.ui(lambda state=state: self.set_forward(state))

    def _forward_keeper(self) -> None:
        while not self.forward_stop:
            if not workstation().enabled:
                for _ in range(5):
                    if self.forward_stop:
                        return
                    time.sleep(1)
                continue
            try:
                state = rdp_forward_health()
                if state != "up":
                    state = update_rdp_forward(force=False)
            except Exception:
                log(traceback.format_exc())
                state = "down"
            self.ui(lambda state=state: self.set_forward(state))
            for _ in range(5):
                if self.forward_stop:
                    return
                time.sleep(1)

    def _paint_local(self) -> None:
        if not self.root.winfo_exists():
            return
        colors = {"on": ON, "off": OFF, "busy": BUSY, "bad": BAD}
        snap = local_snapshot()
        keys = ["tunnel", *[key for key, _title, _port in FRP_WATCHES], "wiki", *self._share_rows]
        for key in keys:
            if key not in self._local_oval:
                continue
            dot, oval = self._local_oval[key]
            dot.itemconfigure(oval, fill=colors.get(snap.get(f"{key}_state"), OFF))
            self._local_detail[key].configure(text=snap.get(f"{key}_text", ""))
        creating = getattr(self, "_vault_creating", False)
        configured = vault_configured()
        mounted = configured and vault_mounted()
        if creating:
            text, fill = "正在创建", BUSY
        elif mounted:
            text, fill = "已打开", ON
        elif configured:
            text, fill = "已锁上", OFF
        else:
            text, fill = "没有密盘", OFF
        self.vault_dot.itemconfigure(self.vault_oval, fill=fill)
        self.vault_status.configure(text=text)
        self._sync_vault_buttons(configured, refit=True)
        if self.root.winfo_exists():
            self.root.after(1000, self._paint_local)

    def _sync_vault_buttons(self, configured: bool, refit: bool) -> None:
        if configured == getattr(self, "_vault_ready", None):
            return
        self._vault_ready = configured
        if configured:
            self.vault_open_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
            self.vault_close_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
            self.vault_create_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        else:
            self.vault_open_btn.grid_remove()
            self.vault_close_btn.grid_remove()
            self.vault_create_btn.grid(row=0, column=0, columnspan=2, sticky="ew")
        if refit:
            self._fit_window(False)

    def open_vault(self) -> None:
        if not vault_configured():
            self.vault_status.configure(text="没有密盘")
            return
        self._start_vault("open", "打开密盘")

    def close_vault(self) -> None:
        if not vault_configured():
            self.vault_status.configure(text="没有密盘")
            return
        self._start_vault("close", "关闭密盘")

    def _start_vault(self, action: str, name: str) -> None:
        self._set_vault_buttons("disabled")
        threading.Thread(target=self._vault_job, args=(action, name), daemon=True).start()

    def _vault_job(self, action: str, name: str) -> None:
        try:
            run_vault_task(action)
        except Exception as exc:
            log(traceback.format_exc())
            self.ui(lambda exc=exc, name=name: self.messagebox.showerror(TITLE, f"{name}没有启动。\n{exc}"))
        finally:
            self.ui(self._enable_vault_buttons)

    def _set_vault_buttons(self, state: str) -> None:
        if not self.root.winfo_exists():
            return
        for button in (self.vault_open_btn, self.vault_close_btn, self.vault_create_btn):
            button.configure(state=state)

    def _enable_vault_buttons(self) -> None:
        self._set_vault_buttons("normal")

    def create_vault(self) -> None:
        tk = self.tk
        win = tk.Toplevel(self.root)
        win.title("创建密盘")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text="填写保存位置、容量和密码。创建时不再弹出系统授权。",
            bg=BG,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=360,
            justify="left",
        ).pack(anchor="w")
        path_var = tk.StringVar(value=r"D:\个人文档\密盘\新密盘.hc")
        size_var = tk.StringVar(value="10")
        pass_var = tk.StringVar()
        again_var = tk.StringVar()
        use_var = tk.BooleanVar(value=True)
        rows = (
            ("保存位置", path_var, False),
            ("容量(GB)", size_var, False),
            ("密码", pass_var, True),
            ("再输入密码", again_var, True),
        )
        for label, var, secret in rows:
            tk.Label(body, text=label, bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(8, 0))
            tk.Entry(
                body,
                textvariable=var,
                show="*" if secret else "",
                font=("Microsoft YaHei UI", 10),
                width=42,
            ).pack(anchor="w")
        tk.Checkbutton(
            body,
            text="创建后，用这个文件作为「打开密盘」",
            variable=use_var,
            bg=BG,
            fg=TEXT,
            activebackground=BG,
            activeforeground=TEXT,
            selectcolor="#ffffff",
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=(8, 0))
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(14, 0))
        self.ttk.Button(
            buttons,
            text="创建",
            style="Primary.TButton",
            command=lambda: self._submit_create(win, path_var, size_var, pass_var, again_var, use_var),
        ).pack(side="right")
        self.ttk.Button(buttons, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, 8))
        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_rootx() + 48}+{self.root.winfo_rooty() + 48}")

    def _submit_create(self, win, path_var, size_var, pass_var, again_var, use_var) -> None:
        path = path_var.get().strip()
        size_text = size_var.get().strip()
        password = pass_var.get()
        again = again_var.get()
        if not path.lower().endswith(".hc"):
            self.messagebox.showerror(TITLE, "保存位置要以 .hc 结尾。", parent=win)
            return
        try:
            size = int(size_text)
        except ValueError:
            self.messagebox.showerror(TITLE, "容量要填整数，单位是 GB。", parent=win)
            return
        if not 1 <= size <= 10240:
            self.messagebox.showerror(TITLE, "容量要在 1 到 10240 GB 之间。", parent=win)
            return
        if not password:
            self.messagebox.showerror(TITLE, "请填写密码。", parent=win)
            return
        if password != again:
            self.messagebox.showerror(TITLE, "两次密码不一致。", parent=win)
            return
        target = Path(path)
        if target.exists():
            if not self.messagebox.askyesno(TITLE, f"已经有这个文件：\n{path}\n\n继续会覆盖它，原来的内容打不开。", parent=win):
                return
        parent = target.parent
        if parent.exists():
            free_gb = shutil.disk_usage(parent).free / (1024 ** 3)
            if size > free_gb - 1:
                self.messagebox.showerror(TITLE, f"这个位置只剩大约 {free_gb:.0f} GB，放不下 {size} GB。", parent=win)
                return
        win.destroy()
        self._vault_creating = True
        self.vault_status.configure(text="正在创建")
        self._set_vault_buttons("disabled")
        threading.Thread(
            target=self._create_job,
            args=(str(target), size, password, bool(use_var.get())),
            daemon=True,
        ).start()

    def _create_job(self, path: str, size: int, password: str, use_as_current: bool) -> None:
        try:
            VAULT_RESULT.unlink(missing_ok=True)
            VAULT_REQUEST.write_text(
                json.dumps({"path": path, "size_gb": size, "password": password}, ensure_ascii=False),
                encoding="utf-8",
            )
            run_vault_task("create")
            deadline = time.time() + 7200
            result = None
            while time.time() < deadline:
                if VAULT_RESULT.exists():
                    try:
                        result = json.loads(VAULT_RESULT.read_text(encoding="utf-8-sig"))
                    except (OSError, json.JSONDecodeError):
                        result = None
                    if isinstance(result, dict):
                        break
                time.sleep(0.5)
            VAULT_REQUEST.unlink(missing_ok=True)
            if not isinstance(result, dict):
                self.ui(lambda: self.messagebox.showerror(TITLE, "创建没有完成。"))
                return
            if result.get("ok") and use_as_current:
                self._point_open_script(path)
            message = str(result.get("message") or "")
            if result.get("ok"):
                self.ui(lambda message=message: self.messagebox.showinfo(TITLE, message or "密盘已创建。"))
            else:
                self.ui(lambda message=message: self.messagebox.showerror(TITLE, message or "创建失败。"))
        except Exception as exc:
            log(traceback.format_exc())
            VAULT_REQUEST.unlink(missing_ok=True)
            self.ui(lambda exc=exc: self.messagebox.showerror(TITLE, f"创建没有启动。\n{exc}"))
        finally:
            self.ui(self._finish_create)

    def _finish_create(self) -> None:
        self._vault_creating = False
        self._enable_vault_buttons()

    def _point_open_script(self, path: str) -> None:
        text = VAULT_OPEN_PS1.read_text(encoding="utf-8")
        lines = []
        replaced = False
        for line in text.splitlines(keepends=True):
            if line.startswith("$vol = "):
                safe = path.replace("'", "''")
                lines.append(f"$vol = '{safe}'\n")
                replaced = True
            else:
                lines.append(line if line.endswith("\n") else line + "\n")
        if not replaced:
            raise RuntimeError("打不开打开脚本")
        VAULT_OPEN_PS1.write_text("".join(lines), encoding="utf-8")
        log(f"当前密盘已改为 {path}")

    def open_wiki(self) -> None:
        self.wiki_btn.configure(state="disabled")
        threading.Thread(target=self._open_wiki_job, daemon=True).start()

    def _open_wiki_job(self) -> None:
        try:
            open_llm_wiki()
        except Exception:
            log(traceback.format_exc())
            _set_local("wiki", "bad", "没打开")
        finally:
            self.ui(lambda: self.wiki_btn.configure(state="normal"))

    def _collect_wechat_features(self) -> dict[str, str]:
        return {
            "online_save_enabled": "1" if self.wechat_enable_var.get() else "0",
            "online_save_interval_minutes": str(self.wechat_interval_var.get() or "5").strip() or "5",
            "online_save_script": self.wechat_script_var.get().strip() or default_wechat_save_script(),
        }

    def _save_wechat_features_from_ui(self) -> None:
        data = self._collect_wechat_features()
        try:
            save_wechat_features(data)
            self.wechat_interval_var.set(str(wechat_save_interval_minutes(data)))
            self.wechat_script_var.set(data["online_save_script"])
            self.wechat_status.configure(text=wechat_last_save_summary(), fg=MUTED)
            log(f"wechat features saved enabled={data['online_save_enabled']} interval={data['online_save_interval_minutes']}")
        except Exception as exc:
            log(traceback.format_exc())
            self.messagebox.showerror(TITLE, f"微信多开自动保存设置没写上。\n{exc}")

    def _browse_wechat_script(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择微信多开保存脚本",
            filetypes=[("可执行文件", "*.exe;*.cmd;*.bat;*.ps1"), ("所有文件", "*.*")],
        )
        if not path:
            return
        if path.lower().endswith(".exe"):
            self.wechat_script_var.set(f'"{path}" --save-online')
        else:
            self.wechat_script_var.set(path)
        self._save_wechat_features_from_ui()

    def _run_wechat_save_now(self) -> None:
        self._save_wechat_features_from_ui()
        self.wechat_run_btn.configure(state="disabled")
        self.wechat_status.configure(text="正在保存…", fg=BUSY)

        def job() -> None:
            ok, detail = run_wechat_online_save(self.wechat_script_var.get().strip())
            summary = wechat_last_save_summary() if ok else detail

            def done() -> None:
                self.wechat_run_btn.configure(state="normal")
                self.wechat_status.configure(text=summary, fg=ON if ok else BAD)
                if ok:
                    self._wechat_last_run = time.time()
                else:
                    self.messagebox.showerror(TITLE, f"立即保存失败。\n{detail}")

            self.ui(done)

        threading.Thread(target=job, daemon=True).start()

    def _tick_wechat_save(self) -> None:
        try:
            data = load_wechat_features()
            if wechat_save_enabled(data) and weixin_running():
                interval = wechat_save_interval_minutes(data) * 60
                if time.time() - self._wechat_last_run >= interval:
                    ok, detail = run_wechat_online_save(data.get("online_save_script"))
                    self._wechat_last_run = time.time()
                    summary = wechat_last_save_summary() if ok else f"自动保存失败：{detail}"
                    color = ON if ok else BAD
                    log(f"wechat autosave ok={ok} detail={detail}")
                    self.ui(lambda: self.wechat_status.configure(text=summary, fg=color))
            else:
                self.ui(lambda: self.wechat_status.configure(text=wechat_last_save_summary(), fg=MUTED))
        except Exception:
            log(traceback.format_exc())
        finally:
            self.root.after(60000, self._tick_wechat_save)

    def remount_shares(self) -> None:
        if self.mount_busy:
            return
        self.mount_busy = True
        self.remount_btn.configure(state="disabled")
        threading.Thread(target=self._remount_job, daemon=True).start()

    def _mount_once(self) -> None:
        self._mount_job(True)

    def _remount_job(self) -> None:
        try:
            recover_abnormal_mounts()
        except Exception:
            log(traceback.format_exc())
            for share in local_links().shares:
                _set_local(share.key, "bad", "失败")
        finally:
            self.mount_busy = False
            self.ui(lambda: self.remount_btn.configure(state="normal"))

    def _mount_job(self, run_scripts: bool) -> None:
        try:
            refresh_shares(run_scripts)
        except Exception:
            log(traceback.format_exc())
            for share in local_links().shares:
                _set_local(share.key, "bad", "失败")
        finally:
            self.mount_busy = False
            self.ui(lambda: self.remount_btn.configure(state="normal"))

    def _load_startup(self) -> None:
        threading.Thread(target=self._load_startup_job, daemon=True).start()

    def _load_startup_job(self) -> None:
        try:
            state = startup_task_state()
        except Exception:
            log(traceback.format_exc())
            state = "missing"
        self.ui(lambda state=state: self._show_startup(state, ""))

    def _show_startup(self, state: str, note: str) -> None:
        if not self.root.winfo_exists():
            return
        self.startup_var.set(state == "on")
        if note:
            text = note
        elif state == "on":
            text = "开机后自动打开"
        else:
            text = "开机不自动打开"
        self.startup_hint.configure(text=text)
        self.startup_check.configure(state="normal")
        self._startup_ready = True

    def _boot_orca_hint_text(self, enabled: bool, note: str, running: bool, found: bool) -> str:
        if note:
            return note
        if not enabled:
            return "开机后不拉起"
        if not found:
            return "找不到本机 Orca"
        if running:
            return "已在运行"
        return "开机后拉起"

    def _show_boot_orca(self, enabled: bool, note: str, running: bool, found: bool) -> None:
        if not self.root.winfo_exists():
            return
        self.boot_orca_var.set(enabled)
        self.boot_orca_hint.configure(text=self._boot_orca_hint_text(enabled, note, running, found))
        self.boot_orca_check.configure(state="normal")
        self._boot_orca_ready = True

    def _ensure_boot_apps(self) -> None:
        threading.Thread(target=self._ensure_boot_apps_job, daemon=True).start()

    def _ensure_boot_apps_job(self) -> None:
        note = ""
        running = False
        found = False
        try:
            result = ensure_boot_apps()
            enabled = bool(load_boot_apps().get("orca"))
            found = orca_exe_path() is not None
            running = orca_running()
            if result.get("orca") == "missing":
                note = "找不到本机 Orca"
            elif result.get("orca") == "started":
                note = "已拉起"
        except Exception:
            log(traceback.format_exc())
            enabled = False
            note = "拉起本机 Orca 失败"
        self.ui(
            lambda enabled=enabled, note=note, running=running, found=found: self._show_boot_orca(
                enabled, note, running, found
            )
        )

    def _toggle_boot_orca(self) -> None:
        if not self._boot_orca_ready:
            return
        want = bool(self.boot_orca_var.get())
        self._boot_orca_ready = False
        self.boot_orca_check.configure(state="disabled")
        self.boot_orca_hint.configure(text="正在保存")
        threading.Thread(target=self._save_boot_orca, args=(want,), daemon=True).start()

    def _save_boot_orca(self, want: bool) -> None:
        note = ""
        enabled = want
        running = False
        found = False
        try:
            save_boot_apps({"orca": want})
            enabled = bool(load_boot_apps().get("orca"))
            found = orca_exe_path() is not None
            if enabled != want:
                note = "没保存上"
            elif want:
                result = ensure_boot_apps()
                if result.get("orca") == "missing":
                    note = "找不到本机 Orca"
                elif result.get("orca") == "started":
                    note = "已拉起"
            running = orca_running()
        except Exception:
            log(traceback.format_exc())
            note = "没保存上"
            try:
                enabled = bool(load_boot_apps().get("orca"))
            except Exception:
                enabled = False
        self.ui(
            lambda enabled=enabled, note=note, running=running, found=found: self._show_boot_orca(
                enabled, note, running, found
            )
        )

    def _set_update_hint(self, text: str) -> None:
        if not self.root.winfo_exists():
            return
        self.update_hint.configure(text=text)

    def _wan_choice_label(self, choice: str) -> str:
        return WAN_CHOICE_LABELS.get(_normalize_wan_choice(choice), WAN_CHOICE_LABELS["auto"])

    def _set_wan_radios(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for radio in self._wan_radios:
            radio.configure(state=state)

    def _apply_wan_view(
        self,
        at_home: bool,
        status: str,
        hint: str,
        choice: str | None = None,
        visible: bool | None = None,
    ) -> None:
        if not self.root.winfo_exists():
            return
        self._wan_ready = False
        show = bool(at_home) if visible is None else bool(visible)
        visibility_changed = self._wan_visible != show
        self._wan_visible = show
        try:
            if choice:
                self.wan_choice_var.set(_normalize_wan_choice(choice))
            self._set_wan_radios(show and at_home)
            self.wan_status.configure(text=status, fg=TEXT if show else MUTED)
            self.wan_hint.configure(text=hint)
        except self.tk.TclError:
            return
        finally:
            self._wan_ready = True
        if visibility_changed:
            self._layout_sections(True)

    def _finish_wan_job(self) -> None:
        self._wan_busy = False

    def _refresh_wan(self) -> None:
        if self._wan_busy:
            return
        self._wan_busy = True
        self._set_wan_radios(False)
        threading.Thread(target=self._wan_job, args=("GET", None), daemon=True).start()

    def _tick_wan(self) -> None:
        try:
            if self.root.winfo_exists() and not self._wan_busy:
                self._refresh_wan()
        except self.tk.TclError:
            return
        if self.root.winfo_exists():
            self.root.after(20000, self._tick_wan)

    def _save_wan_choice(self) -> None:
        if not self._wan_ready or self._wan_busy:
            return
        choice = _normalize_wan_choice(self.wan_choice_var.get())
        try:
            save_wan_settings({"choice": choice})
        except OSError:
            log(traceback.format_exc())
            self.wan_hint.configure(text="本机选择没有保存成功")
            return
        self._wan_busy = True
        self._set_wan_radios(False)
        self.wan_status.configure(text="正在保存")
        self.wan_hint.configure(text=f"已保存：{self._wan_choice_label(choice)}")
        threading.Thread(target=self._wan_job, args=("POST", choice), daemon=True).start()

    def _wan_job(self, method: str, choice: str | None) -> None:
        at_home = False
        try:
            settings = load_wan_settings()
            local_choice = _normalize_wan_choice(choice or settings["choice"])
            at_home = at_home_lan()
            show = wan_should_show()
            if not show:
                self.ui(
                    lambda c=local_choice, home=at_home: self._apply_wan_view(
                        home,
                        "只能在家使用",
                        f"当前选择：{self._wan_choice_label(c)}。出口线路只能在家里局域网使用。",
                        c,
                        False,
                    )
                )
                return
            result = request_wan_router(method, local_choice if method == "POST" else None, settings["router"])
            if result.get("ok") is True:
                remote_choice = _normalize_wan_choice(result.get("choice") or local_choice)
                if remote_choice != settings["choice"] or method == "POST":
                    save_wan_settings({"choice": remote_choice, "router": settings["router"]})
                label = self._wan_choice_label(remote_choice)
                self._wan_last_log = ""
                self.ui(
                    lambda c=remote_choice, text=label: self._apply_wan_view(
                        True,
                        text,
                        f"当前选择：{text}",
                        c,
                        True,
                    )
                )
                return
            detail = str(result.get("error") or "线路接口还没开通")
            note = f"wan {method} failed {detail}"
            if note != self._wan_last_log:
                log(note)
                self._wan_last_log = note
            label = self._wan_choice_label(local_choice)
            self.ui(
                lambda c=local_choice, text=label: self._apply_wan_view(
                    True,
                    "线路接口还没开通",
                    f"已保存：{text}。线路接口还没开通",
                    c,
                    True,
                )
            )
        except Exception:
            log(traceback.format_exc())
            local_choice = _normalize_wan_choice(choice or load_wan_settings()["choice"])
            show = False
            try:
                show = wan_should_show()
            except Exception:
                log(traceback.format_exc())
            if show:
                self.ui(
                    lambda c=local_choice: self._apply_wan_view(
                        True,
                        "线路接口还没开通",
                        f"已保存：{self._wan_choice_label(c)}。线路接口还没开通",
                        c,
                        True,
                    )
                )
            else:
                self.ui(
                    lambda c=local_choice: self._apply_wan_view(
                        False,
                        "只能在家使用",
                        "出口线路只能在家里局域网使用。",
                        c,
                        False,
                    )
                )
        finally:
            self.ui(self._finish_wan_job)

    def _save_update_mode(self) -> None:
        if not self._update_ready:
            return
        mode = str(self.update_mode_var.get() or "manual")
        if mode not in UPDATE_MODES:
            mode = "manual"
        settings = load_update_settings()
        settings["mode"] = mode
        save_update_settings(settings)
        self._set_update_hint(f"当前 {app_version()} · {UPDATE_MODE_LABELS[mode]}")
        if mode == "auto":
            self.root.after(500, self._maybe_auto_update)

    def check_update_now(self) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        self.update_check_btn.configure(state="disabled")
        self._set_update_hint("正在检查更新")
        threading.Thread(target=self._check_update_job, args=(True,), daemon=True).start()

    def _maybe_auto_update(self) -> None:
        if load_update_settings().get("mode") != "auto" or self._update_busy:
            return
        self._update_busy = True
        self.update_check_btn.configure(state="disabled")
        self._set_update_hint("正在自动检查更新")
        threading.Thread(target=self._check_update_job, args=(False,), daemon=True).start()

    def _check_update_job(self, interactive: bool) -> None:
        try:
            info = check_for_update(force=interactive)
            status = info.get("status") or ""
            if status == "available":
                if interactive:
                    self.ui(lambda info=info: self._ask_install_update(info))
                else:
                    self.ui(lambda: self._set_update_hint(info.get("message") or "发现新版本"))
                    self._install_update_job(info, restart=True)
                    return
                return
            self.ui(lambda: self._set_update_hint(info.get("message") or f"当前 {app_version()}"))
            if interactive and status == "current":
                self.ui(
                    lambda info=info: self.messagebox.showinfo(
                        TITLE, info.get("message") or "已是最新版本", parent=self.root
                    )
                )
            elif interactive and status == "off":
                self.ui(
                    lambda: self.messagebox.showinfo(
                        TITLE, "更新检查已关闭。可在底部改成手动或自动。", parent=self.root
                    )
                )
        except Exception as exc:
            log(traceback.format_exc())
            self.ui(lambda: self._set_update_hint("检查更新失败"))
            if interactive:
                self.ui(
                    lambda exc=exc: self.messagebox.showerror(
                        TITLE, f"检查更新失败。\n{exc}", parent=self.root
                    )
                )
        finally:
            if not (locals().get("status") == "available" and not interactive):
                self._update_busy = False
                self.ui(lambda: self.update_check_btn.configure(state="normal"))

    def _ask_install_update(self, info: dict[str, str]) -> None:
        version = info.get("version") or ""
        message = info.get("message") or f"发现新版本 {version}"
        if not self.messagebox.askyesno(
            TITLE,
            f"{message}\n\n现在下载并更新吗？更新后会自动重启功能管理。",
            parent=self.root,
        ):
            settings = load_update_settings()
            settings["skipped"] = version
            settings["last_result"] = f"已跳过 {version}"
            save_update_settings(settings)
            self._set_update_hint(f"已跳过 {version}")
            return
        self._update_busy = True
        self.update_check_btn.configure(state="disabled")
        self._set_update_hint(f"正在更新到 {version}")
        threading.Thread(target=self._install_update_job, args=(info, True), daemon=True).start()

    def _install_update_job(self, info: dict[str, str], restart: bool) -> None:
        try:
            new_version = install_update(info)
            self.ui(lambda: self._set_update_hint(f"已更新到 {new_version}"))
            if restart:
                self.ui(self._restart_for_update)
        except Exception as exc:
            log(traceback.format_exc())
            self.ui(lambda: self._set_update_hint("更新失败"))
            self.ui(
                lambda exc=exc: self.messagebox.showerror(
                    TITLE, f"更新失败。\n{exc}", parent=self.root
                )
            )
            self._update_busy = False
            self.ui(lambda: self.update_check_btn.configure(state="normal"))

    def _restart_for_update(self) -> None:
        try:
            restart_after_update()
        except Exception:
            log(traceback.format_exc())
            self.messagebox.showerror(TITLE, "更新已写入，但自动重启失败。请手动重新打开功能管理。", parent=self.root)
            return
        self._quit()

    def _toggle_startup(self) -> None:
        if not self._startup_ready:
            return
        want = bool(self.startup_var.get())
        self._startup_ready = False
        self.startup_check.configure(state="disabled")
        self.startup_hint.configure(text="正在保存")
        threading.Thread(target=self._save_startup, args=(want,), daemon=True).start()

    def _save_startup(self, want: bool) -> None:
        note = ""
        try:
            set_startup_task(want)
            state = startup_task_state()
            if (state == "on") != want:
                note = "没保存上"
        except Exception:
            log(traceback.format_exc())
            note = "没保存上"
            try:
                state = startup_task_state()
            except Exception:
                state = "missing"
        self.ui(lambda state=state, note=note: self._show_startup(state, note))

    def copy_tunnel(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(workstation().tunnel_command)
        self.root.update()
        self.copy_btn.configure(text="已复制")
        self.root.after(1500, lambda: self.copy_btn.configure(text="复制"))

    def refresh(self) -> None:
        if not workstation().enabled:
            return
        self.set_view("busy", "正在查看", "经 NAS 检查")
        self.set_tunnel("busy", "正在检查", "")
        self.start(self._refresh_job)

    def tick_tunnel(self) -> None:
        if workstation().enabled:
            self._start_tunnel_probe()
        if self.root.winfo_exists():
            self.root.after(20000, self.tick_tunnel)

    def _start_tunnel_probe(self) -> None:
        if self.tunnel_busy:
            return
        self.tunnel_busy = True
        threading.Thread(target=self._tunnel_job, daemon=True).start()

    def _tunnel_job(self) -> None:
        try:
            opened = tunnel_open()
        except Exception:
            log(traceback.format_exc())
            opened = False
        finally:
            self.tunnel_busy = False
        if opened:
            self.ui(lambda: self.set_tunnel("on", "已接通", "外网可连"))
        else:
            self.ui(lambda: self.set_tunnel("off", "未接通", "关机或断开"))

    def _refresh_job(self) -> None:
        self._start_tunnel_probe()
        power, host = read_power()
        when = datetime.now().strftime("%H:%M")
        if power == "on":
            self.ui(lambda: self.set_view("on", "已开机", f"{when} 检查，经 {host}"))
        else:
            self.ui(lambda: self.set_view("off", "已关机", f"{when} 检查，经 {host}"))

    def turn_on(self) -> None:
        if not workstation().enabled:
            return
        if self.power == "on":
            self.set_view("on", "已开机", "电脑已经开着，不用再开机")
            return
        self.set_view("busy", "正在开机", "正在通过 NAS 发送唤醒包")
        self.start(self._on_job)

    def _on_job(self) -> None:
        host, _output = pc_command("on")
        self._wait_power("on", host, "正在开机", "开机后电脑还要等一会儿才能连上")

    def turn_off(self) -> None:
        if not workstation().enabled:
            return
        if self.power == "off":
            self.set_view("off", "已关机", "电脑已经关着")
            return
        if not self.messagebox.askyesno(
            TITLE,
            "确定关闭这台工作站吗？\n\n正在运行的程序会被关掉，未保存的内容会丢失。",
            parent=self.root,
        ):
            return
        self.set_view("busy", "正在关机", "正在通过 NAS 发送关机命令")
        self.start(self._off_job)

    def _off_job(self) -> None:
        host, _output = pc_command("off")
        self._wait_power("off", host, "正在关机", "关机命令已发出，正在等它离线")

    def _wait_power(self, want: str, host: str, title: str, waiting: str) -> bool:
        started = time.monotonic()
        for _ in range(24):
            time.sleep(4)
            try:
                power, host = read_power()
            except RuntimeError as exc:
                text = str(exc)
                self.ui(lambda title=title, text=text: self.set_view("busy", title, text))
                continue
            elapsed = int(time.monotonic() - started)
            if power == want:
                label = "已开机" if want == "on" else "已关机"
                note = f"用了 {elapsed} 秒，经 {host}"
                self.power = want
                self.ui(lambda want=want, label=label, note=note: self.set_view(want, label, note))
                return True
            self.ui(
                lambda title=title, waiting=waiting, elapsed=elapsed: self.set_view(
                    "busy", title, f"{waiting}（已等待 {elapsed} 秒）"
                )
            )
        if want == "on":
            self.ui(lambda: self.set_view("bad", "还没起来", "唤醒包已经发出。可以再点一次开机；如果总是不行，电脑可能完全断电了。"))
        else:
            self.ui(lambda: self.set_view("bad", "还没关掉", "关机命令已经发出，电脑仍在响应。可以稍后再检查。"))
        return False

    def remote_desktop(self) -> None:
        if not workstation().enabled:
            return
        if self.power == "off":
            if not self.messagebox.askyesno(TITLE, "工作站是关的。\n\n要先开机，等它起来后再打开远程桌面吗？", parent=self.root):
                return
            self.set_view("busy", "正在开机", "起来之后会打开远程桌面")
            self.start(self._rdp_from_off)
            return
        self.set_view("busy", "正在连接", "正在打开远程桌面")
        self.start(self._rdp_job)

    def _rdp_from_off(self) -> None:
        host, _output = pc_command("on")
        if not self._wait_power("on", host, "正在开机", "起来之后会打开远程桌面"):
            return
        self.ui(lambda: self.set_view("busy", "正在连接", "电脑已开机，正在打开远程桌面"))
        self._rdp_job()

    def _rdp_job(self) -> None:
        ensure_rdp_tunnel()
        open_mstsc()
        self.ui(lambda: self.set_view("on", "已开机", "远程桌面已打开，登录用 Administrator"))

    def run(self) -> None:
        self.root.mainloop()


LOCAL_LAUNCHER = """Option Explicit
Dim sh, fso, py, pyExe, script, localScript, sharedScript, extra, i, startup, data, code, thisDir, localVbs, desktop, link, ico
Set sh = CreateObject("Wscript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
localScript = fso.GetParentFolderName(WScript.ScriptFullName) & "\\home_pc_power.py"
sharedScript = "Z:\\功能管理\\home_pc_power.py"
startup = False
extra = ""
If WScript.Arguments.Count > 0 Then
  extra = " " & WScript.Arguments(0)
  If WScript.Arguments(0) = "--startup" Then startup = True
End If
If fso.FileExists(localScript) Then
  script = localScript
Else
  script = sharedScript
  If Not fso.FileExists(script) Then
    For i = 1 To 15
      If fso.FileExists(script) Then Exit For
      WScript.Sleep 2000
    Next
  End If
End If
If Not fso.FileExists(script) Then
  If Not startup Then MsgBox "找不到功能管理。请先装到本机程序目录，或先连上共享盘上的功能管理副本。", 48, "功能管理"
  WScript.Quit 1
End If
py = FindPython(sh, fso)
If py = "" Then
  If Not startup Then MsgBox "没有找到 Python。请先安装 Python 3，装到用户目录的 Programs\\Python，或安装时勾选 Add python.exe to PATH。", 48, "功能管理"
  WScript.Quit 1
End If
code = sh.Run(py & " -c " & Chr(34) & "import win32api" & Chr(34), 0, True)
If code <> 0 Then
  If startup Then WScript.Quit 1
  pyExe = Replace(py, "pythonw.exe", "python.exe")
  MsgBox "这台电脑还没有 pywin32，开始安装。安装时请稍等。", 64, "功能管理"
  code = sh.Run(pyExe & " -m pip install --user --disable-pip-version-check pywin32", 1, True)
  If code <> 0 Then
    MsgBox "pywin32 没有装上。请打开命令行执行：" & vbCrLf & "python -m pip install pywin32", 48, "功能管理"
    WScript.Quit 1
  End If
End If
data = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\\home-pc-power")
If Not fso.FolderExists(data) Then fso.CreateFolder data
thisDir = fso.GetParentFolderName(WScript.ScriptFullName)
If StrComp(thisDir, "Z:\\功能管理", 1) = 0 Then
  localVbs = data & "\\start_home_pc.vbs"
  fso.CopyFile WScript.ScriptFullName, localVbs, True
  desktop = sh.SpecialFolders("Desktop") & "\\功能管理.lnk"
  Set link = sh.CreateShortcut(desktop)
  If (Not fso.FileExists(desktop)) Or (InStr(1, link.Arguments, "Z:\\功能管理", 1) > 0) Then
    link.TargetPath = "wscript.exe"
    link.Arguments = "//nologo " & Chr(34) & localVbs & Chr(34)
    link.WorkingDirectory = data
    link.WindowStyle = 7
    ico = thisDir & "\\home-pc.ico"
    If fso.FileExists(ico) Then link.IconLocation = ico
    link.Description = "功能管理"
    link.Save
  End If
End If
sh.CurrentDirectory = data
sh.Run py & " " & Chr(34) & script & Chr(34) & extra, 0, False

Function FindPython(sh, fso)
  Dim candidates, i, root, folder, exe
  FindPython = ""
  candidates = Array( _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\\Programs\\Python\\Python313\\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\\Programs\\Python\\Python312\\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\\Programs\\Python\\Python311\\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\\Python313\\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\\Python312\\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\\Python311\\pythonw.exe") _
  )
  For i = 0 To UBound(candidates)
    If fso.FileExists(candidates(i)) Then
      FindPython = Chr(34) & candidates(i) & Chr(34)
      Exit Function
    End If
  Next
  root = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\\Programs\\Python")
  If fso.FolderExists(root) Then
    For Each folder In fso.GetFolder(root).SubFolders
      exe = folder.Path & "\\pythonw.exe"
      If fso.FileExists(exe) Then
        FindPython = Chr(34) & exe & Chr(34)
        Exit Function
      End If
    Next
  End If
End Function
"""


def ensure_local_launcher() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    write_share_bootstrap()
    text = LOCAL_LAUNCHER.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
    try:
        current = LAUNCHER_PATH.read_text(encoding="gbk").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeError):
        current = ""
    if current != text:
        LAUNCHER_PATH.write_bytes(text.replace("\n", "\r\n").encode("gbk"))


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not ICON_PATH.exists():
        write_icon(ICON_PATH)
    load_workstation()
    load_company_desktop()
    load_local_links()
    load_wan_settings()
    load_boot_apps()
    ensure_local_launcher()
    load_section_order()
    if "--check" in sys.argv:
        if not workstation().enabled:
            print("未配置工作站")
            return
        power, host = read_power()
        print(f"{power} via {host}")
        print(f"tunnel {'on' if tunnel_open() else 'off'}")
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Handsome.FeatureHub")
    startup = "--startup" in sys.argv
    if startup:
        SHOW_FLAG.unlink(missing_ok=True)
    if already_running(focus=not startup):
        return
    import tkinter as tk

    def report(exc_type, exc, tb) -> None:
        log("".join(traceback.format_exception(exc_type, exc, tb)))
        try:
            from tkinter import messagebox

            messagebox.showerror(TITLE, f"出现问题，详情已写入日志。\n{exc}")
        except tk.TclError:
            pass

    sys.excepthook = report
    App(startup=startup).run()


if __name__ == "__main__":
    main()
