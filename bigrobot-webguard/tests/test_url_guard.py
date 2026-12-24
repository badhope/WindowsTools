"""url_guard 单测：scheme、元数据、内网 IP、IPv4-mapped、userinfo、DNS 混合结果。"""
from __future__ import annotations

import socket

import pytest

from bigrobot_webguard_core import url_guard
from bigrobot_webguard_core.url_guard import UnsafeUrl, check_url, is_metadata_host, is_public_ip, resolve_public

PUBLIC_IP = "93.184.216.34"


class FakeAddrInfo:
    def __init__(self, ips):
        self._ips = ips

    def __call__(self, host, port, *a, **kw):
        if isinstance(self._ips, Exception):
            raise self._ips
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)) for ip in self._ips]


@pytest.mark.parametrize("url", [
    "", "   ", "ftp://example.com/a", "file:///etc/passwd", "javascript:alert(1)",
    "data:text/html,<h1>x</h1>", "gopher://127.0.0.1:6379/_INFO", "//example.com/x",
    "http://", "http:///path", "http://user:pass@93.184.216.34/", "http://user@93.184.216.34/",
    "http://93.184.216.34:99999/", "http://example.com:notaport/",
    "http://93.184.216.34/\x00", "http://93.184.216.34/" + "a" * 3000,
])
def test_rejects_malformed_or_dangerous_urls(url):
    with pytest.raises(UnsafeUrl):
        check_url(url)


@pytest.mark.parametrize("host", [
    "169.254.169.254", "METADATA.GOOGLE.INTERNAL", "metadata.google.internal.",
    "metadata", "100.100.100.200", "fd00:ec2::254", "169.254.170.2",
])
def test_metadata_hosts_are_blocked(host):
    assert is_metadata_host(host)
    with pytest.raises(UnsafeUrl):
        check_url(f"http://{host}/latest/meta-data/")


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.1.1",
    "0.0.0.0", "224.0.0.1", "100.64.0.1", "198.18.0.1", "240.0.0.1",
    "::1", "fe80::1", "fc00::1", "ff02::1", "::", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
])
def test_private_and_special_ips_are_not_public(ip):
    import ipaddress
    assert not is_public_ip(ipaddress.ip_address(ip))


def test_public_ips_pass():
    import ipaddress
    for ip in ("93.184.216.34", "1.1.1.1", "2606:4700:4700::1111"):
        assert is_public_ip(ipaddress.ip_address(ip))
    # 直接给公网 IP 字面量不需要 DNS
    assert check_url("https://93.184.216.34/page") == "https://93.184.216.34/page"
    assert check_url("  http://93.184.216.34:8080/x  ") == "http://93.184.216.34:8080/x"


def test_resolve_public_rejects_if_any_ip_is_private(monkeypatch):
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo([PUBLIC_IP, "127.0.0.1"]))
    with pytest.raises(UnsafeUrl) as exc:
        check_url("http://rebind.example/x")
    assert "内网" in str(exc.value)


def test_resolve_public_all_public_ok_and_dedup(monkeypatch):
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo([PUBLIC_IP, PUBLIC_IP, "2606:4700:4700::1111"]))
    assert resolve_public("good.example") == [PUBLIC_IP, "2606:4700:4700::1111"]
    assert check_url("https://good.example/a?b=1") == "https://good.example/a?b=1"


def test_resolve_public_handles_dns_failures_and_empty(monkeypatch):
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo(socket.gaierror("nope")))
    with pytest.raises(UnsafeUrl) as exc:
        check_url("http://nxdomain.example/")
    assert "解析失败" in str(exc.value)

    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo([]))
    with pytest.raises(UnsafeUrl):
        check_url("http://empty.example/")

    with pytest.raises(UnsafeUrl):
        resolve_public("")


def test_localhost_domain_resolving_to_loopback_is_rejected(monkeypatch):
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo(["127.0.0.1"]))
    with pytest.raises(UnsafeUrl):
        check_url("http://localhost:8000/admin")


def test_ipv6_scope_id_is_stripped(monkeypatch):
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", FakeAddrInfo(["fe80::1%eth0"]))
    with pytest.raises(UnsafeUrl):
        resolve_public("scoped.example")


def test_metadata_hostname_short_circuits_before_dns(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("metadata host 不应进入 DNS 解析")
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", boom)
    with pytest.raises(UnsafeUrl) as exc:
        check_url("http://169.254.169.254/latest/meta-data/")
    assert "元数据" in str(exc.value)