"""Public patent text (Google Patents), EuropePMC/Crossref lookup, and online PDF table extraction."""
import html
import io
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

USER_AGENT = "mri-chemkit/0.1 (+https://github.com/)"


def _fetch_bytes(url: str, *, timeout: float = 20.0) -> bytes:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} 抓取失败: {url}") from exc
    except URLError as exc:
        raise RuntimeError(f"网络连接失败: {exc.reason}") from exc


def _strip_html(raw: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_google_patent(patent_id_or_url: str, *, max_chars: int = 8000, timeout: float = 20.0) -> dict:
    """Fetch public patent metadata, abstract, and description excerpt from Google Patents."""
    raw = str(patent_id_or_url).strip()
    if not raw:
        raise ValueError("专利号或链接不能为空")
    if raw.startswith(("http://", "https://")):
        url = raw
        pid = raw.rstrip("/").split("/")[-1]
    else:
        pid = re.sub(r"\s+", "", raw).upper()
        url = f"https://patents.google.com/patent/{quote(pid)}/en"
    page = _fetch_bytes(url, timeout=timeout).decode("utf-8", errors="replace")

    title_m = re.search(r'<meta\s+name="DC\.title"\s+content="([^"]+)"', page)
    date_m = re.search(r'<meta\s+name="DC\.date"\s+scheme="dateSubmitted"\s+content="([^"]+)"', page)
    abs_m = re.search(r'<section[^>]*itemprop="abstract"[^>]*>(.*?)</section>', page, re.S | re.I)
    claims_m = re.search(r'<section[^>]*itemprop="claims"[^>]*>(.*?)</section>', page, re.S | re.I)
    desc_m = re.search(r'<section[^>]*itemprop="description"[^>]*>(.*?)</section>', page, re.S | re.I)

    return {
        "source": "Google Patents",
        "patent_id": pid,
        "url": url,
        "title": html.unescape(title_m.group(1)).strip() if title_m else "",
        "filing_date": date_m.group(1).strip() if date_m else "",
        "abstract": _strip_html(abs_m.group(1))[:2000] if abs_m else "",
        "claims_excerpt": _strip_html(claims_m.group(1))[:max_chars // 2] if claims_m else "",
        "description_excerpt": _strip_html(desc_m.group(1))[:max_chars] if desc_m else "",
    }


def search_europepmc(query: str, *, limit: int = 10, timeout: float = 15.0) -> dict:
    q = str(query).strip()
    if not q:
        raise ValueError("检索词不能为空")
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={quote(q)}&format=json&pageSize={int(limit)}&resultType=core"
    )
    data = json.loads(_fetch_bytes(url, timeout=timeout).decode("utf-8"))
    items = []
    for r in data.get("resultList", {}).get("result", []):
        items.append({
            "pmid": r.get("pmid"),
            "pmcid": r.get("pmcid"),
            "doi": r.get("doi"),
            "title": r.get("title"),
            "year": r.get("pubYear"),
            "journal": r.get("journalTitle"),
            "is_open_access": r.get("isOpenAccess") == "Y",
            "abstract": (r.get("abstractText") or "")[:600],
        })
    return {"source": "EuropePMC", "query": q, "count": len(items), "results": items}


def extract_pdf_tables(source: str, *, max_pages: int = 20, timeout: float = 25.0) -> dict:
    """Extract structured tables from a public PDF URL or local PDF file via optional `pdfplumber`."""
    try:
        import pdfplumber  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "未安装 pdfplumber，请运行 `pip install pdfplumber` 或 `pip install -e 'tools/chemkit[pdf]'` 后重试。"
        ) from exc

    src = str(source).strip()
    if src.startswith(("http://", "https://")):
        raw = _fetch_bytes(src, timeout=timeout)
        pdf_obj = pdfplumber.open(io.BytesIO(raw))
    else:
        p = Path(src)
        if not p.exists():
            raise FileNotFoundError(f"未找到 PDF 文件: {p}")
        pdf_obj = pdfplumber.open(p)

    tables_out = []
    with pdf_obj as pdf:
        total_pages = len(pdf.pages)
        for idx, page in enumerate(pdf.pages[:max_pages], 1):
            for t_idx, tbl in enumerate(page.extract_tables() or [], 1):
                clean_rows = [
                    [("" if cell is None else str(cell).strip()) for cell in row]
                    for row in tbl
                    if any(cell for cell in row)
                ]
                if clean_rows:
                    tables_out.append({
                        "page": idx,
                        "table_index": t_idx,
                        "rows": clean_rows,
                    })
    return {
        "source": src,
        "total_pages": total_pages,
        "scanned_pages": min(total_pages, max_pages),
        "table_count": len(tables_out),
        "tables": tables_out,
    }
