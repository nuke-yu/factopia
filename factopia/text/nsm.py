"""① 采集：英国 FCA 国家存储机制 NSM（data.fca.org.uk）中 FTSE 100 公司的定期公告。

- 股票池：configs/universe/uk.csv；按公司名在 NSM 发行人索引中查出 LEI。发行人索引的名称检索
  只支持单个词（多词查询服务器报错），按公司名逐词检索、在结果里按完整名称匹配，名称最短
  （通常为母公司）者优先；结果写入 lei_map.csv 供人工核对。
- 公告：默认只取可与上一期比较的定期公告（年报、年度业绩公告、半年报、季报）。NSM 检索接口的
  类型 / 类别筛选在服务器端不可用（返回错误），类型取回后本地过滤；同一年度的年度业绩公告与
  年报内容重叠，作为各自独立系列（series_by_subtype）处理。
- 时间：published_at = 公告发布时间（publication_date，UTC）；transmitted_at = 提交时间
  （submitted_date）。实际可获取时间与生效交易日由 signal 模块按处理延迟和交易所日历计算。
- 原文：RNS 公告为 XHTML（.html），年报多为 ESEF 打包（.zip 内 reports/ 下的 .xhtml 或
  .html，可逾百 MB，流式解析全文并跳过 ix:header 隐藏事实），个别为 PDF（沿用法国采集器
  只取前 40 页）；保存原始文件（raw/<id>.<ext>）与抽取出的段落（docs/<id>.json），从不覆盖原文。
- 许可：NSM 网站条款为版权所有、未授予再利用许可（不同于 AMF 的 Licence Ouverte 2.0），
  模拟数据之外的正式使用前需合规确认（Spec 第 11.3.2 节）。
"""
import http.client
import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from html.parser import HTMLParser

import pandas as pd

from factopia.text.amf import MAX_PAGES, _download, paragraphs
from factopia.text.common import CONFIGS, DATASETS, ds_dir, read_json, sha, write_json

API = "https://api.data.fca.org.uk/search"   # NSM 网页检索（data.fca.org.uk）背后的检索接口
BASE = "https://data.fca.org.uk/artefacts/"  # 公告原文存放地址（download_link 的前缀）
UA = {"User-Agent": "factopia-poc (research; FCA NSM)"}
PAGE = 1000                # 接口单页条数（翻页窗口为 10000，与网页检索一致）

# NSM 公告类型（type 字段，小写比较）→ 可与上一期比较的定期公告；其余类型（持股变动、回购、
# 临时公告等）数量大且不可比，不采集。与 AMF 的 PERIODIC（年报/半年报/季报）对应。
PERIODIC = ("annual financial report", "final results", "preliminary results", "half-year financial report",
            "interim results", "1st quarter results", "3rd quarter results")
STOP = {"group", "plc", "holdings", "holding", "company", "the", "and", "of", "ltd", "limited"}
# 匹配阶段只忽略法律形式后缀：Holdings / Group 等词可能是发行人之间的区别（HSBC Holdings ≠ HSBC Bank）
SUFFIX = {"plc", "ltd", "limited", "company", "the", "and", "of"}


def _post(index: str, body: dict, retries: int = 6) -> dict:
    """POST 检索接口（NSM 网页检索同款请求）；查询写错（4xx）不重试，带上接口返回的原因。"""
    url = f"{API}?index={index}"
    data = json.dumps(body).encode("utf-8")
    for k in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers={**UA, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise RuntimeError(f"NSM 接口返回 {e.code}：{e.read()[:300].decode(errors='replace')}") from e
            if k == retries - 1:
                raise RuntimeError(f"NSM 接口请求失败：{e}") from e
            time.sleep(3 * (k + 1))
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            if k == retries - 1:
                raise RuntimeError(f"NSM 接口请求失败：{e}") from e
            time.sleep(3 * (k + 1))


def _words(name: str) -> list[str]:
    return [w for w in re.split(r"[^0-9A-Za-z&]+", name) if w]


def _norm(name: str) -> str:
    """名称归一化：大写、去标点，按空格分词后比较（M&G / P.L.C. 等写法差异）。"""
    return " ".join(re.split(r"[^0-9A-Z]+", name.upper())).strip()


def _best(cands: list[dict], name: str) -> dict | None:
    """候选发行人里选公司名全部词（法律形式后缀除外）都出现、名称最短的一个（母公司通常名称最短）。"""
    words = [w for w in _norm(name).split() if w.casefold() not in SUFFIX]
    hits = [c for c in cands if all(w in _norm(c.get("entity_name") or "").split() for w in words)]
    return min(hits, key=lambda c: len(c.get("entity_name") or "")) if hits else None


def resolve_leis(symbols: list[str] | None = None) -> pd.DataFrame:
    """股票池公司名 → LEI（按 NSM 发行人索引）；只查尚未解析的代码，逐个写入，可中断后继续。"""
    uni = pd.read_csv(CONFIGS / "universe" / "uk.csv")
    path = ds_dir("uk") / "lei_map.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    known = pd.read_csv(path) if path.exists() else pd.DataFrame(
        columns=["instrument", "name", "issuer_name", "lei", "n_candidates"])
    for sym, name in zip(uni["symbol"], uni["name"]):
        if (symbols and sym not in symbols) or sym in set(known["instrument"]):
            continue
        cands, seen, best = [], set(), None
        for w in _words(name):              # 逐词检索（索引的名称检索只支持单个词）
            if w.casefold() in STOP:
                continue
            for order in ("asc", "desc"):   # 名称排序两端各取一页，减少常见词匹配被截断
                r = _post("issuer-index", {"from": 0, "size": 100,
                                           "issuerSearch": [{"name": "entity_name", "value": w}],
                                           "sort": "entity_name", "sortorder": order})
                for h in r.get("hits", {}).get("hits", []):     # asc / desc 两页可能重复，按 LEI 去重
                    s = h.get("_source") or {}
                    if s.get("lei") and s["lei"] not in seen:
                        seen.add(s["lei"])
                        cands.append(s)
            if best := _best(cands, name):
                break
        row = {"instrument": sym, "name": name, "issuer_name": best["entity_name"] if best else None,
               "lei": best["lei"] if best else None, "n_candidates": len(cands)}
        known = pd.concat([known, pd.DataFrame([row])], ignore_index=True)
        known.to_csv(path, index=False)
        print(f"{sym} → {row['lei']}（{row['issuer_name']}）", flush=True)
    order = {s: k for k, s in enumerate(uni["symbol"])}
    return known.sort_values("instrument", key=lambda c: c.map(order)).reset_index(drop=True)


def _iso(t: str | None) -> str | None:
    """统一为 +00:00 偏移的 ISO 时间（接口返回 Z 结尾，部分含毫秒）。"""
    if not t:
        return None
    t = re.sub(r"\.\d+Z$", "Z", t)
    return t[:-1] + "+00:00" if t.endswith("Z") else t


def _row(s: dict) -> dict:
    dl = s.get("download_link") or ""
    t = s.get("type")
    return {"id": s.get("disclosure_id"), "lei": s.get("lei"), "company": (s.get("company") or "").strip().rstrip(";"),
            "published_at": _iso(s.get("publication_date")), "transmitted_at": _iso(s.get("submitted_date")),
            "title": s.get("headline"), "language": "en", "type_fr": None, "subtype_fr": t,
            "type_en": s.get("category_group"), "subtype_en": t, "url": BASE + dl if dl else None,
            "document_format": s.get("document_format"), "download_link": dl}


def list_filings(lei: str, start: str, end: str | None, include_all: bool = False) -> list[dict]:
    """按 LEI 与发布时间列出公告（默认只取定期公告，include_all=True 时取全部类型）；
    start / end 为 ISO 日期，end 含端（到该日止）。"""
    out, offset = [], 0
    while offset < 9900:       # 接口翻页窗口为 10000
        date = {"name": "publication_date", "value": {"from": start}}
        if end:
            date["value"]["to"] = end
        body = {"from": offset, "size": PAGE, "primarySearch": [{"name": "lei", "value": lei}], "latestFlag": "Y",
                "criteriaObj": {"criteria": [], "dateCriteria": [date]}, "sort": "publication_date", "sortorder": "asc"}
        r = _post("nsm-search", body)
        batch = r.get("hits", {}).get("hits", [])
        out += [_row(h["_source"]) for h in batch
                if include_all or (h["_source"].get("type") or "").casefold() in PERIODIC]
        if len(batch) < PAGE:
            break
        offset += PAGE
    return out


class _Text(HTMLParser):
    """HTML / XHTML → 文本：块级标签换行，忽略样式、脚本与头部内容。"""
    BLOCKS = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
              "table", "section", "article", "blockquote", "contentset"}
    SKIP = {"style", "script", "head", "ix:header"}   # ix:header：ESEF 内联 XBRL 隐藏事实（数 MB、无正文）

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_text(data: bytes, limit: int | None = None) -> str:
    p = _Text()
    p.feed((data[:limit] if limit else data).decode("utf-8", errors="replace"))
    p.close()
    return "".join(p.parts)


def _stream_text(fobj) -> str:
    """流式解析大文件（ESEF 报告可达百 MB 以上）：分块喂给解析器，避免整读入内存；
    逐块喂给可保持标签上下文（按字节切片会把样式与属性值误当正文）。"""
    p = _Text()
    while chunk := fobj.read(1 << 20):
        p.feed(chunk.decode("utf-8", errors="replace"))
    p.close()
    return "".join(p.parts)


def fetch_doc(filing: dict) -> dict:
    from pypdf import PdfReader

    d = ds_dir("uk")
    ext = {"Plain text": ".html", "PDF": ".pdf", "Tagged": ".zip"}.get(filing.get("document_format"), ".bin")
    raw = d / "raw" / f"{filing['id']}{ext}"
    if not raw.exists():
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(_download(BASE + filing["download_link"]))
    name = raw.name.lower()
    if name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw.read_bytes()))
        pages = reader.pages[:MAX_PAGES]
        text = "\n\n".join((p.extract_text() or "") for p in pages)
        pages_total, pages_read = len(reader.pages), len(pages)
    else:
        pages_total = pages_read = None
        if name.endswith(".html"):
            text = html_text(raw.read_bytes())
        else:                     # ESEF 打包（zip）：取 reports/ 下的报告文档（.xhtml 或 .html）流式解析
            with zipfile.ZipFile(raw) as z:
                xs = [e for e in z.namelist() if e.lower().endswith((".xhtml", ".html"))]
                entry = next((e for e in xs if "/reports/" in e.lower()),
                             max(xs, key=lambda e: z.getinfo(e).file_size) if xs else None)
                text = ""
                if entry:
                    with z.open(entry) as f:
                        text = _stream_text(f)
    paras = paragraphs(text)
    return {"id": filing["id"], "pages_total": pages_total, "pages_read": pages_read,
            "paragraphs": [{"i": i, "text": p, "sha": sha(p)} for i, p in enumerate(paras)]}


def collect(companies: int | None = None, start: str = "2019-01-01", end: str | None = None,
            max_per_company: int | None = None, only: list[str] | None = None) -> pd.DataFrame:
    """采集元数据与原文；已下载的不重复下载（可中断后继续）。"""
    d = ds_dir("uk")
    cfg = DATASETS["uk"]
    uni = pd.read_csv(CONFIGS / "universe" / "uk.csv")["symbol"].tolist()
    wanted = only or (uni[:companies] if companies else uni)
    leis = resolve_leis(wanted)
    leis = leis[leis["instrument"].isin(wanted)].dropna(subset=["lei"])
    meta_path = d / "filings.parquet"
    old = pd.read_parquet(meta_path) if meta_path.exists() else pd.DataFrame()
    rows = []
    for inst, lei, issuer in zip(leis["instrument"], leis["lei"], leis["issuer_name"]):
        filings = [f for f in list_filings(lei, start, end) if f["published_at"]]
        if max_per_company:
            filings = filings[-max_per_company:]            # 最近的若干篇
        print(f"{inst} {issuer} {lei}: {len(filings)} 篇", flush=True)
        for f in filings:
            doc_path = d / "docs" / f"{f['id']}.json"
            if not doc_path.exists():
                try:
                    write_json(doc_path, fetch_doc(f))
                except Exception as e:  # 个别文档损坏或无法抽取文本：记录后跳过
                    print(f"  跳过 {f['id']}：{e}", flush=True)
                    continue
            doc = read_json(doc_path)
            rows.append({**f, "instrument": inst, "n_paragraphs": len(doc["paragraphs"]),
                         "source": cfg["source"], "licence": cfg["licence"], "simulated": False})
    new = pd.DataFrame(rows)
    meta = pd.concat([old, new]).drop_duplicates("id", keep="last") if len(old) else new
    meta = meta.sort_values("published_at").reset_index(drop=True)
    meta.to_parquet(meta_path, index=False)
    return meta
