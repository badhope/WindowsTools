"""URL 抓取的安全护栏（SSRF）——移植自 BigRobot `core/url_guard.py`（MIT）并加固。

默认拒绝，显式放行才通：
1. 只允许 http / https，且 URL 不能带账号密码、不能有畸形端口；
2. 解析出的**每一个** IP 都必须是公网地址（不用「第一个」判断，防 DNS 轮询绕过；
   IPv4-mapped IPv6 按内嵌的 IPv4 判定）；
3. 云元数据地址（169.254.169.254 / 100.100.100.200 / fd00:ec2::254 等）单独拉黑；
4. 协议层的重定向每一跳都重新校验（由 fetcher 负责，最多 MAX_REDIRECTS 跳）。
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"http", "https"}
MAX_REDIRECTS = 3
MAX_BYTES = 2_000_000

# 云元数据地址：无论内网是否放行都必须拒绝
_METADATA_HOSTS = {
    "169.254.169.254",          # AWS / GCP / 阿里云 / Azure 通用元数据
    "metadata.google.internal",  # GCP
    "metadata",                  # 常见内网短名
    "100.100.100.200",           # 阿里云
    "fd00:ec2::254",             # AWS IPv6 元数据
    "169.254.170.2",             # AWS ECS task metadata
}


class UnsafeUrl(ValueError):
    pass


def _strip_host(host: str) -> str:
    return (host or "").strip().lower().rstrip(".")


def is_metadata_host(host: str) -> bool:
    """只判定云元数据地址（即使部署在内网也绝不允许抓取）。"""
    h = _strip_host(host)
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    return h in _METADATA_HOSTS


def is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """公网单播地址判定。IPv4-mapped IPv6 拆出内嵌 IPv4 再判。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        not ip.is_global          # 100.64/10 运营商 NAT、198.18/15 基准测试等非公网段
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or getattr(ip, "is_site_local", False)
    )


# 兼容 BigRobot 的旧名字
_is_public = is_public_ip


def resolve_public(host: str, port: int = 0) -> list[str]:
    """解析主机名，返回全部公网 IP；任何一个非公网就整体拒绝。"""
    host = _strip_host(host)
    if not host:
        raise UnsafeUrl("URL 缺少主机名")
    if is_metadata_host(host):
        raise UnsafeUrl("拒绝访问云元数据地址")
    try:
        infos = socket.getaddrinfo(host, port or None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeUrl(f"域名解析失败：{host}") from e
    except UnicodeError as e:
        raise UnsafeUrl(f"主机名不合法：{host}") from e
    if not infos:
        raise UnsafeUrl(f"域名没有可用地址：{host}")
    out: list[str] = []
    for info in infos:
        raw = str(info[4][0])
        # 去掉 IPv6 scope id（fe80::1%eth0）
        raw = raw.split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError as e:
            raise UnsafeUrl(f"无法识别的地址：{raw}") from e
        if not is_public_ip(ip):
            raise UnsafeUrl(f"拒绝访问内网地址：{ip}")
        if raw not in out:
            out.append(raw)
    return out


def check_url(url: str) -> str:
    """校验 URL 可安全抓取，返回去掉首尾空白后的 URL；不安全抛 UnsafeUrl。"""
    url = (url or "").strip()
    if not url:
        raise UnsafeUrl("URL 为空")
    if len(url) > 2048:
        raise UnsafeUrl("URL 过长")
    if any(ord(ch) < 0x20 for ch in url):
        raise UnsafeUrl("URL 含控制字符")
    try:
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ALLOWED_SCHEMES:
            raise UnsafeUrl(f"只支持 http/https，收到：{parsed.scheme or '(空)'}")
        if parsed.username is not None or parsed.password is not None:
            raise UnsafeUrl("URL 不允许包含账号密码")
        host = parsed.hostname
        if not host:
            raise UnsafeUrl("URL 缺少主机名")
        port = parsed.port  # 畸形端口在这里抛 ValueError
    except ValueError as e:
        if isinstance(e, UnsafeUrl):
            raise
        raise UnsafeUrl(f"URL 格式不合法：{e}") from e

    if is_metadata_host(host):
        raise UnsafeUrl("拒绝访问云元数据地址")
    resolve_public(host, port or (443 if scheme == "https" else 80))
    return url