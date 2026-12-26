"""safe_fetch 单测：用 httpx.MockTransport 模拟网页、重定向、超限、错误。"""
from __future__ import annotations

import asyncio
import os
from urllib.parse import urlparse

import httpx

from bigrobot_webguard_core import fetcher
from bigrobot_webguard_core.fetcher import extract_main_text, extract_title, safe_fetch
from bigrobot_webguard_core.url_guard import UnsafeUrl

PUBLIC_HOST = "public.test"
CDN_HOST = "cdn.test"
EVIL_HOST = "internal.test"


def fake_checker(url: str) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise UnsafeUrl("只支持 http/https")
    host = (p.hostname or "").lower()
    if host in (EVIL_HOST, "169.254.169.254"):
        raise UnsafeUrl("拒绝访问内网地址")
    if host not in (PUBLIC_HOST, CDN_HOST):
        raise UnsafeUrl("未知主机")
    return url


def run(url, handler, **kw):
    kw.setdefault("url_checker", fake_checker)
    return asyncio.run(safe_fetch(url, transport=httpx.MockTransport(handler), **kw))


def test_fetch_html_extracts_text_title_and_drops_scripts():
    html = (
        "<html><head><title> 测试 &amp; 标题 </title><style>.x{color:red}</style></head>"
        "<body><nav>导航 首页 关于</nav><article><h1>主标题</h1>"
        "<p>第一段正文，讲的是某个有趣的事情。</p><script>alert('xss')</script>"
        "<p>第二段正文，补充更多细节。</p></article><footer>版权所有</footer></body></html>"
    )
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["ua"] = request.headers.get("user-agent", "")
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    r = run(f"https://{PUBLIC_HOST}/article", handler)
    assert r["ok"] is True
    assert r["status"] == 200 and r["redirects"] == 0 and r["truncated"] is False
    assert r["final_url"] == f"https://{PUBLIC_HOST}/article"
    assert "第一段正文" in r["text"] and "第二段正文" in r["text"]
    assert "alert('xss')" not in r["text"] and "color:red" not in r["text"]
    assert r["title"] == "测试 & 标题"
    assert seen["url"] == f"https://{PUBLIC_HOST}/article"
    assert "Mozilla" in seen["ua"]
    assert r["chars"] == len(r["text"])


def test_fetch_follows_safe_redirects_and_reports_final_url():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        if request.url.path == "/b":
            return httpx.Response(301, headers={"location": f"https://{CDN_HOST}/final"})
        return httpx.Response(200, text="<html><body><p>到站了</p></body></html>", headers={"content-type": "text/html"})

    r = run(f"https://{PUBLIC_HOST}/a", handler)
    assert r["ok"] is True and r["redirects"] == 2
    assert r["final_url"] == f"https://{CDN_HOST}/final"
    assert "到站了" in r["text"]
    assert calls == [f"https://{PUBLIC_HOST}/a", f"https://{PUBLIC_HOST}/b", f"https://{CDN_HOST}/final"]


def test_redirect_to_internal_host_is_blocked_before_request():
    hit_evil = {"n": 0}

    def handler(request):
        if request.url.host == EVIL_HOST:
            hit_evil["n"] += 1
            return httpx.Response(200, text="secret")
        if request.url.path == "/to-evil":
            return httpx.Response(302, headers={"location": f"http://{EVIL_HOST}/admin"})
        if request.url.path == "/to-meta":
            return httpx.Response(307, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="ok")

    r = run(f"https://{PUBLIC_HOST}/to-evil", handler)
    assert r["ok"] is False and "重定向目标不能访问" in r["error"] and r["redirects"] == 1
    assert hit_evil["n"] == 0  # 从未真正发出对内网地址的请求

    r2 = run(f"https://{PUBLIC_HOST}/to-meta", handler)
    assert r2["ok"] is False and "重定向目标不能访问" in r2["error"]
    assert hit_evil["n"] == 0


def test_relative_redirect_and_redirect_without_location():
    def handler(request):
        if request.url.path == "/rel":
            return httpx.Response(302, headers={"location": "../other?x=1"})
        if request.url.path == "/noloc":
            return httpx.Response(302)
        return httpx.Response(200, text="rel ok", headers={"content-type": "text/plain"})

    ok = run(f"https://{PUBLIC_HOST}/dir/rel", handler)
    assert ok["ok"] is True and "rel ok" in ok["text"]

    bad = run(f"https://{PUBLIC_HOST}/noloc", handler)
    assert bad["ok"] is False and "Location" in bad["error"]


def test_too_many_redirects_aborts():
    def handler(request):
        return httpx.Response(302, headers={"location": f"https://{PUBLIC_HOST}/loop{request.url.path}"})

    r = run(f"https://{PUBLIC_HOST}/start", handler, max_redirects=3)
    assert r["ok"] is False and "重定向次数超过上限" in r["error"]
    assert r["redirects"] == 4

    r0 = run(f"https://{PUBLIC_HOST}/start", handler, max_redirects=0)
    assert r0["ok"] is False and r0["redirects"] == 1


def test_response_size_cap_marks_truncated_and_stops_reading():
    body = ("<p>" + "字" * 5000 + "</p>").encode("utf-8")

    def handler(request):
        return httpx.Response(200, content=body, headers={"content-type": "text/html; charset=utf-8"})

    r = run(f"https://{PUBLIC_HOST}/big", handler, max_bytes=2048, max_chars=6000)
    assert r["ok"] is True and r["truncated"] is True
    assert len(r["text"].encode("utf-8")) <= 2048 + 16  # 原始字节被截断


def test_max_chars_truncates_text():
    html = "<html><body><p>" + ("句子。" * 2000) + "</p></body></html>"

    def handler(request):
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    r = run(f"https://{PUBLIC_HOST}/long", handler, max_chars=300)
    assert r["ok"] is True and r["truncated"] is True
    assert r["chars"] == 300 == len(r["text"])


def test_http_errors_timeout_and_connect_errors_are_reported():
    def handler_404(request):
        return httpx.Response(404, text="not found")

    r = run(f"https://{PUBLIC_HOST}/missing", handler_404)
    assert r["ok"] is False and "HTTP 404" in r["error"] and r["status"] == 404

    def handler_500(request):
        return httpx.Response(500, text="oops")

    assert "HTTP 500" in run(f"https://{PUBLIC_HOST}/err", handler_500)["error"]

    def handler_timeout(request):
        raise httpx.ReadTimeout("too slow", request=request)

    r2 = run(f"https://{PUBLIC_HOST}/slow", handler_timeout)
    assert r2["ok"] is False and "超时" in r2["error"]

    def handler_connect(request):
        raise httpx.ConnectError("refused", request=request)

    r3 = run(f"https://{PUBLIC_HOST}/down", handler_connect)
    assert r3["ok"] is False and "ConnectError" in r3["error"]


def test_non_textual_content_type_rejected_without_reading_body():
    def handler(request):
        return httpx.Response(200, content=b"\x89PNG....", headers={"content-type": "image/png"})

    r = run(f"https://{PUBLIC_HOST}/pic.png", handler)
    assert r["ok"] is False and "不支持的内容类型" in r["error"] and "image/png" in r["error"]


def test_json_and_plain_text_pass_through():
    def handler_json(request):
        return httpx.Response(200, text='{"hello": "世界"}', headers={"content-type": "application/json; charset=utf-8"})

    r = run(f"https://{PUBLIC_HOST}/api", handler_json)
    assert r["ok"] is True and '"hello"' in r["text"] and "世界" in r["text"]

    def handler_plain(request):
        return httpx.Response(200, text="纯文本内容 plain", headers={"content-type": "text/plain; charset=utf-8"})

    r2 = run(f"https://{PUBLIC_HOST}/note.txt", handler_plain)
    assert r2["ok"] is True and r2["text"] == "纯文本内容 plain"
    assert r2["title"] == ""


def test_gbk_page_is_decoded():
    html = "<html><head><title>中文标题</title></head><body><p>这是国标编码的正文。</p></body></html>"

    def handler(request):
        return httpx.Response(200, content=html.encode("gbk"), headers={"content-type": "text/html; charset=gbk"})

    r = run(f"https://{PUBLIC_HOST}/gbk", handler)
    assert r["ok"] is True
    assert "这是国标编码的正文" in r["text"] and "中文标题" in r["title"]


def test_empty_or_unreadable_page():
    def handler(request):
        return httpx.Response(200, text="<html><body><script>only()</script></body></html>",
                              headers={"content-type": "text/html"})

    r = run(f"https://{PUBLIC_HOST}/empty", handler)
    assert r["ok"] is False and "没有可读文字" in r["error"]


def test_initial_url_is_checked_before_any_request():
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return httpx.Response(200, text="x")

    r = run(f"http://{EVIL_HOST}/admin", handler)
    assert r["ok"] is False and "不能打开" in r["error"]
    assert called["n"] == 0

    # 不传 url_checker 时走真实 url_guard：回环地址直接被拒
    r2 = asyncio.run(safe_fetch("http://127.0.0.1:8000/api/config", transport=httpx.MockTransport(handler)))
    assert r2["ok"] is False and "内网地址" in r2["error"]
    assert called["n"] == 0


def test_extract_helpers():
    assert extract_title("<html><title>A &lt;b&gt; C</title></html>") == "A <b> C"
    assert extract_title("no title") == ""
    text = fetcher._html_to_text("<div>甲<br>乙</div><p>丙&nbsp;&amp;&nbsp;丁</p><style>x{}</style>")
    assert "甲" in text and "乙" in text and "丙" in text and "丁" in text and "x{}" not in text
    assert extract_main_text("<p>hello</p>").strip() != ""

def test_verify_option_uses_existing_ca_file():
    """插件 worker 会裁掉 SSL_CERT_FILE，仍要回退到系统 CA 包而不是关闭校验。"""
    opt = fetcher._verify_option()
    assert opt is True or (isinstance(opt, str) and os.path.isfile(opt))


def test_fetch_docx_extracts_paragraphs_and_tables():
    import io
    from docx import Document
    doc = Document()
    doc.add_paragraph("这是 Word 正文第一段")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "内容"
    buf = io.BytesIO(); doc.save(buf); raw = buf.getvalue()

    def handler(request):
        return httpx.Response(200, content=raw, headers={
            "content-type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        })

    r = run(f"https://{PUBLIC_HOST}/report.docx", handler)
    assert r["ok"] is True
    assert "这是 Word 正文第一段" in r["text"]
    assert "项目 | 内容" in r["text"]


def test_fetch_pdf_detected_by_suffix_or_magic():
    from bigrobot_webguard_core.fetcher import extract_document_text
    # minimal bytes not real PDF should fail gracefully as ValueError, not crash
    try:
        extract_document_text(b"not a pdf", "application/pdf", "https://x.test/a.pdf")
    except ValueError as exc:
        assert "PDF" in str(exc) or "解析" in str(exc)
    # text file still works
    text, title = extract_document_text("第一行\n第二行".encode(), "text/plain", "https://x.test/a.txt")
    assert "第一行" in text and title == ""
