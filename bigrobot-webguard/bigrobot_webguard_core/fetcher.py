"""SSRF 安全的网页抓取器：逐跳校验重定向 + 流式限长 + 正文提取。

移植自 BigRobot `core/tools.py::tool_read_webpage` / `_extract_main_text` /
`_html_to_text` 与 `core/extensions.py::install_from_url` 的逐跳校验思路（MIT），
改成不依赖全局配置的纯异步函数，便于测试与在 LangBot 插件里复用。
"""
from __future__ import annotations

import html as _html
import io
import os
import re
from dataclasses import asdict, dataclass
from typing import Callable, Optional
from urllib.parse import urlencode, urljoin, urlparse

import httpx
from defusedxml import ElementTree as DefusedET
from lxml import html as lxml_html

from . import url_guard
from .url_guard import MAX_BYTES, MAX_REDIRECTS, UnsafeUrl

MAX_CHARS = 6000
MIN_CHARS = 200
DEFAULT_CHARS = 2000

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LangBot-BigRobotWebguard/0.1)",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,application/pdf,q=0.8,application/vnd.openxmlformats-officedocument.wordprocessingml.document;q=0.8,text/plain;q=0.7,*/*;q=0.1",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_TEXTUAL_TYPES = ("text/", "application/xhtml", "application/xml", "application/json")

UrlChecker = Callable[[str], str]


@dataclass
class FetchResult:
    ok: bool = False
    url: str = ""
    final_url: str = ""
    status: int = 0
    title: str = ""
    text: str = ""
    chars: int = 0
    truncated: bool = False
    redirects: int = 0
    content_type: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _ok(url: str, **kw) -> dict:
    return FetchResult(ok=True, url=url, **kw).to_dict()


def _fail(url: str, error: str, **kw) -> dict:
    return FetchResult(ok=False, url=url, error=error, **kw).to_dict()


def _clamp_chars(value) -> int:
    try:
        n = int(str(value))
    except (TypeError, ValueError):
        return DEFAULT_CHARS
    return max(MIN_CHARS, min(MAX_CHARS, n))


def _html_to_text(raw: str) -> str:
    """HTML 片段 → 纯文本（用 lxml 解析，避免正则清洗在畸形 HTML 上丢正文）。"""
    if not raw:
        return ""
    try:
        doc = lxml_html.fromstring(raw)
        for bad in doc.xpath("//script|//style|//noscript|//svg|//template"):
            bad.drop_tree()
        text = " ".join(t.strip() for t in doc.itertext() if t and t.strip())
    except Exception:
        text = _html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    text = re.sub(r"[ \t\xa0\r]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_DOC_SUFFIXES = (".pdf", ".docx", ".doc", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".log", ".yaml", ".yml")


def _doc_kind(content_type: str = "", url: str = "") -> str:
    """识别可解析的文档类型：pdf / docx / doc(旧版不支持) / text。"""
    ct = (content_type or "").lower()
    path = urlparse(url or "").path.lower()
    if "pdf" in ct or path.endswith(".pdf"):
        return "pdf"
    if "wordprocessingml" in ct or path.endswith(".docx"):
        return "docx"
    if "msword" in ct or path.endswith(".doc"):
        return "doc"
    if any(path.endswith(suf) for suf in _DOC_SUFFIXES if suf not in (".pdf", ".docx", ".doc")):
        return "text"
    return ""


def extract_document_text(raw: bytes, content_type: str = "", url: str = "") -> tuple[str, str]:
    """从 PDF / DOCX / 纯文本里抽正文；返回 (text, title)。失败抛 ValueError。"""
    kind = _doc_kind(content_type, url)
    if not kind:
        if raw.startswith(b"%PDF-"):
            kind = "pdf"
        elif raw[:4] == b"PK\x03\x04" and "word" in (content_type or "").lower():
            kind = "docx"
    if kind == "pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except Exception as exc:
            raise ValueError("服务器缺少 PDF 解析库") from exc
        try:
            reader = PdfReader(io.BytesIO(raw))
        except Exception as exc:
            raise ValueError(f"PDF 打不开（{type(exc).__name__}）") from exc
        pages = list(reader.pages)[:40]
        parts = []
        for page in pages:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            if text.strip():
                parts.append(text.strip())
        title = ""
        try:
            title = str((reader.metadata or {}).get("/Title") or "")[:200]
        except Exception:
            pass
        return "\n".join(parts).strip(), title
    if kind == "docx":
        try:
            from docx import Document  # type: ignore
        except Exception as exc:
            raise ValueError("服务器缺少 Word 解析库") from exc
        try:
            doc = Document(io.BytesIO(raw))
        except Exception as exc:
            raise ValueError(f"Word 文档打不开（{type(exc).__name__}）") from exc
        parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [(c.text or "").strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        title = ""
        try:
            title = str(doc.core_properties.title or "")[:200]
        except Exception:
            pass
        if not title and parts:
            title = parts[0][:80]
        return "\n".join(parts).strip(), title
    if kind == "doc":
        raise ValueError("旧版 .doc 暂不支持，请另存为 docx 或 pdf")
    decoded = _decode(raw, content_type)
    if "html" in (content_type or "").lower() or "<html" in decoded[:3000].lower() or "<title" in decoded[:3000].lower():
        return extract_main_text(decoded), extract_title(decoded)
    return decoded.strip(), ""


def extract_main_text(raw: str) -> str:
    """HTML → 正文。优先 trafilatura（生态正文抽取器），失败时退回 lxml 文本清洗。"""
    if not raw:
        return ""
    if "<" in raw:  # 纯 JSON / 纯文本不必过正文抽取
        try:
            import trafilatura  # type: ignore

            out = trafilatura.extract(
                raw,
                include_comments=False,
                include_tables=True,
                include_links=False,
                favor_precision=True,
                deduplicate=True,
            )
            if out and out.strip():
                return out.strip()
        except Exception:  # 解析失败不能阻断读取（HTML 畸形很常见）
            pass
    return _html_to_text(raw)

def extract_title(raw: str) -> str:
    if not raw:
        return ""
    try:
        doc = lxml_html.fromstring(raw)
        nodes = doc.xpath("//title")
        title = nodes[0].text_content() if nodes else ""
    except Exception:
        return ""
    return re.sub(r"\s+", " ", title).strip()[:200]

def _charset_of(content_type: str) -> str:
    m = re.search(r"charset=([\w\-]+)", (content_type or "").lower())
    return m.group(1) if m else ""


def _verify_option() -> str | bool:
    """用系统 CA 包校验证书。LangBot 插件 worker 会裁掉环境变量（包括
    SSL_CERT_FILE），导致默认 CA 路径不信任本机代理证书；这里显式回退到
    操作系统信任库，不关闭 TLS 校验。"""
    for path in (os.environ.get("SSL_CERT_FILE"), "/etc/ssl/certs/ca-certificates.crt",
                 "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem"):
        if path and os.path.isfile(path):
            return path
    return True


def _decode(raw: bytes, content_type: str) -> str:
    candidates = []
    cs = _charset_of(content_type)
    if cs:
        candidates.append(cs)
    # 常见中文站声明错误时的兜底：先用 utf-8，失败再试 gb18030
    candidates += ["utf-8", "gb18030"]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


async def safe_fetch(
    url: str,
    *,
    max_chars: int = DEFAULT_CHARS,
    max_bytes: int = MAX_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    timeout_s: float = 15.0,
    url_checker: Optional[UrlChecker] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> dict:
    """抓取公网网页并返回纯文本。任何失败都返回 ok=False 的 dict，不抛网络异常。"""
    checker: UrlChecker = url_checker or url_guard.check_url
    try:
        current = checker(url)
    except UnsafeUrl as exc:
        return _fail(str(url or ""), f"这个链接不能打开：{exc}")

    limit_chars = _clamp_chars(max_chars)
    limit_bytes = max(1024, min(int(max_bytes), 20_000_000))
    hops_allowed = max(0, min(int(max_redirects), 10))
    timeout = httpx.Timeout(max(1.0, min(float(timeout_s), 60.0)))
    redirects = 0

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            verify=_verify_option(),
            follow_redirects=False,
            headers=_HEADERS,
            transport=transport,
        ) as client:
            while True:
                async with client.stream("GET", current) as resp:
                    status = resp.status_code
                    if status in _REDIRECT_CODES:
                        location = resp.headers.get("location") or resp.headers.get("Location") or ""
                        if not location:
                            return _fail(url, "页面返回重定向但没有 Location 头", status=status, redirects=redirects)
                        redirects += 1
                        if redirects > hops_allowed:
                            return _fail(url, f"重定向次数超过上限（{hops_allowed} 跳），已停止", status=status, redirects=redirects)
                        nxt = urljoin(str(resp.url), location.strip())
                        try:
                            current = checker(nxt)
                        except UnsafeUrl as exc:
                            return _fail(url, f"重定向目标不能访问：{exc}", status=status, redirects=redirects)
                        continue

                    content_type = (resp.headers.get("content-type") or "").strip()
                    ctype_l = content_type.lower()
                    doc_kind = _doc_kind(content_type, current)
                    if ctype_l and not any(t in ctype_l for t in _TEXTUAL_TYPES) and not doc_kind and "octet-stream" not in ctype_l:
                        return _fail(url, f"不支持的内容类型：{content_type.split(';')[0][:60]}（支持网页/文本/PDF/Word）",
                                     status=status, redirects=redirects, content_type=content_type)

                    if status >= 400:
                        return _fail(url, f"页面返回 HTTP {status}", status=status,
                                     redirects=redirects, content_type=content_type)

                    chunks: list[bytes] = []
                    total = 0
                    truncated = False
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        if total + len(chunk) > limit_bytes:
                            chunks.append(chunk[: limit_bytes - total])
                            truncated = True
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                    raw = b"".join(chunks)
                    final_url = str(resp.url)
                    break
    except httpx.TimeoutException:
        return _fail(url, "抓取超时", redirects=redirects)
    except httpx.HTTPError as exc:
        return _fail(url, f"打不开这个页面（{type(exc).__name__}）", redirects=redirects)
    except UnsafeUrl as exc:  # 理论上前面已处理，兜底
        return _fail(url, f"这个链接不能打开：{exc}", redirects=redirects)
    except Exception as exc:  # noqa: BLE001 —— 抓取器不向对话管线抛异常
        return _fail(url, f"抓取出错（{type(exc).__name__}: {exc}）"[:200], redirects=redirects)

    final_kind = _doc_kind(content_type, final_url) or _doc_kind(content_type, current)
    if final_kind in ("pdf", "docx", "doc") or raw.startswith(b"%PDF-") or (
        raw[:4] == b"PK\x03\x04" and "word" in ctype_l
    ):
        try:
            text, title = extract_document_text(raw, content_type, final_url)
        except ValueError as exc:
            return _fail(url, str(exc), status=status, final_url=final_url,
                         redirects=redirects, content_type=content_type, truncated=truncated)
    else:
        decoded = _decode(raw, content_type)
        if "html" in ctype_l or "<html" in decoded[:3000].lower() or "<title" in decoded[:3000].lower():
            text = extract_main_text(decoded)
            title = extract_title(decoded[:200_000])
        else:
            text = decoded.strip()
            title = ""
    if not text.strip():
        return _fail(url, "页面打开了，但没有可读文字（可能是纯图、扫描件或需要登录）",
                     status=status, final_url=final_url, redirects=redirects,
                     content_type=content_type, truncated=truncated)
    if len(text) > limit_chars:
        text = text[:limit_chars]
        truncated = True
    return _ok(
        url,
        final_url=final_url,
        status=status,
        title=title,
        text=text,
        chars=len(text),
        truncated=truncated,
        redirects=redirects,
        content_type=content_type,
    )

async def search_web(
    query: str,
    *,
    limit: int = 5,
    timeout_s: float = 15.0,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> dict:
    """用必应 RSS 搜索结果做轻量联网搜索，返回标题/链接/摘要。"""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "query": "", "engine": "bing-rss", "results": [], "error": "搜索词为空"}
    try:
        n = max(3, min(8, int(limit)))
    except (TypeError, ValueError):
        n = 5
    url = "https://www.bing.com/search?" + urlencode(
        {"format": "rss", "q": q[:200], "setlang": "zh-hans", "mkt": "zh-CN"}
    )
    try:
        url_guard.check_url(url)
    except UnsafeUrl as exc:
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [], "error": str(exc)}
    timeout = httpx.Timeout(max(3.0, min(float(timeout_s), 30.0)))
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            verify=_verify_option(),
            follow_redirects=False,
            headers=_HEADERS,
            transport=transport,
        ) as client:
            current, content = url, b""
            for _hop in range(MAX_REDIRECTS + 1):
                async with client.stream("GET", current) as resp:
                    if resp.status_code in _REDIRECT_CODES:
                        location = resp.headers.get("location") or ""
                        if not location:
                            return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                                    "error": "搜索服务重定向缺少 Location"}
                        current = url_guard.check_url(urljoin(str(resp.url), location.strip()))
                        continue
                    if resp.status_code >= 400:
                        return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                                "error": f"搜索服务返回 HTTP {resp.status_code}"}
                    chunks, total = [], 0
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        if total + len(chunk) > MAX_BYTES:
                            return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                                    "error": "搜索结果响应过大"}
                        chunks.append(chunk)
                        total += len(chunk)
                    content = b"".join(chunks)
                    break
            else:
                return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                        "error": "搜索服务重定向过多"}
        root = DefusedET.fromstring(content)
        out = []
        for item in root.findall("./channel/item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = _html_to_text(item.findtext("description") or "")
            if not title or not link:
                continue
            if len(desc) > 320:
                desc = desc[:320].rstrip() + "…"
            out.append({"title": title[:180], "url": link, "snippet": desc})
            if len(out) >= n:
                break
        return {"ok": True, "query": q, "engine": "bing-rss", "count": len(out), "results": out}
    except httpx.TimeoutException:
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [], "error": "搜索超时"}
    except UnsafeUrl as exc:
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [], "error": f"搜索重定向不能访问：{exc}"}
    except DefusedET.ParseError:
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [], "error": "搜索结果解析失败"}
    except httpx.HTTPError as exc:
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                "error": f"搜索请求失败（{type(exc).__name__}）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "query": q, "engine": "bing-rss", "results": [],
                "error": f"搜索出错（{type(exc).__name__}: {exc}）"[:200]}
