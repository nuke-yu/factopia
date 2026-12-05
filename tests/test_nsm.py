"""英国 FCA NSM 采集器（factopia/text/nsm.py）单元测试：不联网，检索接口与下载全部 mock。

运行：python -m unittest tests.test_nsm -v
"""
import tempfile
import unittest
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from unittest import mock
import zipfile

import pandas as pd

from factopia.text import nsm

LONG = "The group faced material cost pressure in the second half as energy prices rose sharply across European markets."


def src(disclosure_id="D1", lei="L1", company="HSBC Holdings plc;", headline="Annual Financial Report 2024",
        publication_date="2024-05-01T08:00:00.123Z", submitted_date="2024-04-30T17:00:00Z",
        typ="Annual Financial Report", category_group="Financial results", document_format="Plain text",
        download_link="NSM/Portal/D1.html") -> dict:
    """构造 NSM 检索接口的 _source 结构。"""
    return {"disclosure_id": disclosure_id, "lei": lei, "company": company, "headline": headline,
            "publication_date": publication_date, "submitted_date": submitted_date, "type": typ,
            "type_code": "001", "category_group": category_group, "document_format": document_format,
            "source": "RNS", "download_link": download_link, "latest_flag": "Y", "hist_seq": 1}


def hit(s: dict) -> dict:
    return {"_source": s}


def search_response(rows: list[dict]) -> dict:
    return {"hits": {"total": {"value": len(rows)}, "hits": rows}}


class NsmTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="nsm-test-"))
        self.uk = self.root / "runtime" / "text" / "uk"
        conf = self.root / "configs" / "universe"
        conf.mkdir(parents=True)
        pd.DataFrame({"symbol": ["HSB.L", "SHL.L"], "name": ["HSBC Holdings plc", "Shell plc"]}).to_csv(
            conf / "uk.csv", index=False)

    def _patched(self, **kwargs):
        """CONFIGS / ds_dir 指到临时目录；其余（_post、_download、PAGE 等）按需覆盖。"""
        out = [mock.patch.object(nsm, "CONFIGS", self.root / "configs"),
               mock.patch.object(nsm, "ds_dir", side_effect=lambda ds: self.root / "runtime" / "text" / ds)]
        out += [mock.patch.object(nsm, k, v) for k, v in kwargs.items()]
        return out

    def _context(self, **kwargs) -> ExitStack:
        """同时启用全部补丁（for/with 逐个进出会让前面的补丁失效）。"""
        stack = ExitStack()
        for m in self._patched(**kwargs):
            stack.enter_context(m)
        return stack

    def test_iso(self):
        self.assertIsNone(nsm._iso(None))
        self.assertEqual(nsm._iso("2024-05-01T08:00:00Z"), "2024-05-01T08:00:00+00:00")
        self.assertEqual(nsm._iso("2024-05-01T08:00:00.123Z"), "2024-05-01T08:00:00+00:00")
        self.assertEqual(nsm._iso("2024-05-01T08:00:00+00:00"), "2024-05-01T08:00:00+00:00")

    def test_row_mapping(self):
        row = nsm._row(src())
        self.assertEqual(row["id"], "D1")
        self.assertEqual(row["lei"], "L1")
        self.assertEqual(row["company"], "HSBC Holdings plc")          # 去掉末尾分号
        self.assertEqual(row["published_at"], "2024-05-01T08:00:00+00:00")
        self.assertEqual(row["transmitted_at"], "2024-04-30T17:00:00+00:00")
        self.assertIsNone(row["type_fr"])
        self.assertEqual(row["subtype_fr"], "Annual Financial Report")  # series 分组用（英文值，同 demo 数据）
        self.assertEqual(row["subtype_en"], "Annual Financial Report")
        self.assertEqual(row["type_en"], "Financial results")
        self.assertEqual(row["language"], "en")
        self.assertEqual(row["url"], nsm.BASE + "NSM/Portal/D1.html")
        self.assertEqual(row["document_format"], "Plain text")

    def test_best_full_word_and_shortest(self):
        cands = [{"entity_name": "HSBC BANK PLC", "lei": "L2"}, {"entity_name": "HSBC HOLDINGS PLC", "lei": "L1"}]
        self.assertEqual(nsm._best(cands, "HSBC Holdings plc")["lei"], "L1")     # 全词匹配 + 名称最短
        self.assertIsNone(nsm._best(cands, "HSBC Bank Holdings"))                # 缺词不匹配
        self.assertIsNone(nsm._best([{"entity_name": "AIRTELICA PLC"}], "Airtel Africa"))  # 不是子串匹配
        self.assertEqual(nsm._best([{"entity_name": "SHELL PLC"}, {"entity_name": "SHELL MIDSTREAM & PLC"}],
                                   "Shell plc")["entity_name"], "SHELL PLC")

    def test_list_filings_filter_and_pagination(self):
        bodies = []

        def post(index, body, retries=6):
            bodies.append((index, body))
            if len(bodies) == 1:      # 第一页满页（PAGE=2）→ 翻页；第二页不满 → 停止
                return search_response([hit(src(typ="Annual Financial Report")),
                                        hit(src(disclosure_id="D2", typ="Total Voting Rights"))])
            return search_response([hit(src(disclosure_id="D3", typ="Final Results"))])

        with self._context(PAGE=2, _post=mock.Mock(side_effect=post)):
            out = nsm.list_filings("L1", "2024-01-01", "2024-12-31")
        self.assertEqual([f["id"] for f in out], ["D1", "D3"])      # 非定期类型（Total Voting Rights）被过滤
        self.assertEqual(len(bodies), 2)
        for index, body in bodies:
            self.assertEqual(index, "nsm-search")
            self.assertEqual(body["primarySearch"], [{"name": "lei", "value": "L1"}])
            self.assertEqual(body["criteriaObj"]["dateCriteria"][0]["value"], {"from": "2024-01-01", "to": "2024-12-31"})
            self.assertEqual(body["latestFlag"], "Y")
        self.assertEqual([b["from"] for _, b in bodies], [0, 2])    # 翻页偏移

    def test_list_filings_end_optional_and_include_all(self):
        bodies = []

        def post(index, body, retries=6):
            bodies.append(body)
            return search_response([hit(src(typ="Shareholding"))])

        with self._context(PAGE=5, _post=mock.Mock(side_effect=post)):
            out = nsm.list_filings("L1", "2024-01-01", None, include_all=True)
        self.assertEqual(len(out), 1)                               # include_all 保留非定期类型
        self.assertEqual(bodies[0]["criteriaObj"]["dateCriteria"][0]["value"], {"from": "2024-01-01"})

    def test_resolve_leis_writes_map_and_skips_known(self):
        index = {"HSBC": [{"entity_name": "HSBC HOLDINGS PLC", "lei": "L1"},
                          {"entity_name": "HSBC BANK PLC", "lei": "L2"}],
                 "Shell": [{"entity_name": "SHELL PLC", "lei": "L3"}]}
        calls = []

        def post(idx, body, retries=6):
            word = body["issuerSearch"][0]["value"]
            calls.append(word)
            return search_response([hit({"entity_name": e["entity_name"], "lei": e["lei"]}) for e in index.get(word, [])])

        with self._context(_post=mock.Mock(side_effect=post)):
            leis = nsm.resolve_leis()
            n_before = len(calls)
            again = nsm.resolve_leis()                              # 已解析的不再查询
        self.assertEqual(len(calls), n_before)
        self.assertEqual(leis["instrument"].tolist(), ["HSB.L", "SHL.L"])
        self.assertEqual(leis["lei"].tolist(), ["L1", "L3"])
        self.assertEqual(again["lei"].tolist(), ["L1", "L3"])
        saved = pd.read_csv(self.uk / "lei_map.csv")
        self.assertEqual(saved["issuer_name"].tolist(), ["HSBC HOLDINGS PLC", "SHELL PLC"])
        self.assertEqual(saved["n_candidates"].tolist(), [2, 1])

    def test_html_text_skips_style_and_head(self):
        html = (b'<html><head><title>IGNORED</title></head><style>p{color:red}</style>'
                b'<ix:header><ix:hidden>HIDDENFACT</ix:hidden></ix:header>'
                b'<body><p>Para one</p><div>Div text</div></body></html>')
        text = nsm.html_text(html)
        self.assertIn("Para one", text)
        self.assertIn("Div text", text)
        self.assertNotIn("color", text)
        self.assertNotIn("IGNORED", text)
        self.assertNotIn("HIDDENFACT", text)          # ESEF 隐藏事实不进正文

    def test_fetch_doc_html_and_resume(self):
        filing = {"id": "X1", "document_format": "Plain text", "download_link": "NSM/Portal/X1.html"}
        html = f"<html><body><p>{LONG}</p></body></html>".encode()
        dl = mock.Mock(return_value=html)
        with self._context(_download=dl):
            doc = nsm.fetch_doc(filing)
            nsm.fetch_doc(filing)                               # 原文已保存：不再下载
        self.assertEqual(dl.call_count, 1)
        self.assertIsNone(doc["pages_total"])
        self.assertIsNone(doc["pages_read"])
        self.assertEqual(len(doc["paragraphs"]), 1)
        self.assertEqual(doc["paragraphs"][0]["i"], 0)
        self.assertEqual(doc["paragraphs"][0]["sha"], nsm.sha(LONG))
        self.assertTrue((self.uk / "raw" / "X1.html").exists())

    def test_fetch_doc_esef_zip(self):
        filing = {"id": "X2", "document_format": "Tagged", "download_link": "NSM/Portal/X2.zip"}
        xhtml = (f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
                 f'<ix:header><ix:hidden>{"f" * 300}</ix:hidden></ix:header><body><p>{LONG}</p></body></html>')
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xbrl/instance.xml", "<xbrl/>")              # 非 xhtml 的包内文件不取
            z.writestr("reports/L1-2024.xhtml", xhtml)
        with self._context(_download=mock.Mock(return_value=buf.getvalue())):
            doc = nsm.fetch_doc(filing)
        self.assertEqual(doc["paragraphs"][0]["text"], LONG)        # ix:header 隐藏事实不进正文
        self.assertIsNone(doc["pages_total"])
        self.assertTrue((self.uk / "raw" / "X2.zip").exists())

    def test_fetch_doc_esef_zip_html_entry(self):
        filing = {"id": "X3", "document_format": "Tagged", "download_link": "NSM/Portal/X3.zip"}
        html = f'<html><body><p>{LONG}</p></body></html>'
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("taxonomy/lab-en.xml", "<labels/>")          # 非 html 的包内文件不取
            z.writestr("reports/L1-2024-T01.html", html)            # ESEF 报告也可能是 .html 后缀
        with self._context(_download=mock.Mock(return_value=buf.getvalue())):
            doc = nsm.fetch_doc(filing)
        self.assertEqual(doc["paragraphs"][0]["text"], LONG)
        self.assertTrue((self.uk / "raw" / "X3.zip").exists())


if __name__ == "__main__":
    unittest.main()
