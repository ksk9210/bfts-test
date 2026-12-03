import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import parser as P  # noqa: E402
import collect  # noqa: E402

FX = ROOT / "tests" / "fixtures"


def read(name):
    return (FX / name).read_text(encoding="utf-8")


def job_data(name):
    return P.extract_next_data(read(name))["props"]["pageProps"]["data"]["jobData"]


# ---------------- 一覧 ----------------
def test_list_page():
    lp = P.parse_list_page(read("list_kw_denkikouji_p0.html"))
    assert lp.job_ids == ["jk8e34b29a6d96ee46", "jk782ff0fee0e5d412", "jkacc72fb737ccefa9",
                          "jkf49b10a88949ca02", "jk1b9a004bb68acd5b"]
    assert lp.total_count == 1777
    assert lp.total_count_type == "AT_LEAST"
    assert lp.current_page == 0
    assert lp.next_cursor == "FIXTURE_CURSOR_1"
    assert lp.is_bot is False
    assert lp.cards["jk8e34b29a6d96ee46"]["companyName"] == "株式会社イデオーク"


def test_list_last_page():
    lp = P.parse_list_page(read("list_kw_denkikouji_p1_synthetic.html"))
    assert lp.job_ids == []
    assert lp.next_cursor is None


def test_list_fallback_links_only():
    html = '<html><body><a href="/viewjob/jkabc123/">a</a><a href="/viewjob/jkabc123/">b</a>' \
           '<a href="https://next.rikunabi.com/viewjob/jkdef456/">c</a></body></html>'
    lp = P.parse_list_page(html)
    assert lp.job_ids == ["jkabc123", "jkdef456"]
    assert lp.next_cursor is None


# ---------------- 詳細 ----------------
REQUIRED = ["求人ID", "URL", "求人タイトル", "会社名", "仕事内容", "応募資格", "給与", "給与詳細",
            "勤務地", "勤務地詳細", "雇用形態", "勤務時間", "休日休暇", "福利厚生", "掲載開始日",
            "事業内容", "本社所在地", "代表者"]


def test_detail_next_data_all_fields():
    html = read("detail_jk8e34b29a6d96ee46.html")
    rec = P.parse_detail_page(html, "https://next.rikunabi.com/viewjob/jk8e34b29a6d96ee46/")
    for col in REQUIRED:
        assert rec.get(col), col
    jd = job_data("detail_jk8e34b29a6d96ee46.html")
    # 本文は切り詰めずにそのまま
    assert rec["仕事内容"] == jd["jobDescriptionContent"]
    assert rec["応募資格"] == jd["qualificationContent"]
    assert rec["仕事内容"].rstrip().endswith("ひと通りの対応ができるようになります！")
    assert "幹部候補採用" in rec["応募資格"]
    assert rec["求人ID"] == "jk8e34b29a6d96ee46"
    assert rec["URL"] == "https://next.rikunabi.com/viewjob/jk8e34b29a6d96ee46/"
    assert rec["雇用形態"] == "業務委託"
    assert rec["給与"] == "月給50万円～250万円"
    assert rec["掲載開始日"] == "2026/11/26（木）"
    assert rec["仕事の特徴"] == "社員登用あり / 即日勤務OK"
    assert rec["職種分類"] == "建築/土木/プラント専門職 / 職人/現場作業員"
    assert rec["募集人数"] == "募集人数：常時募集"
    assert rec["企業紹介(サイト掲載の要約)"].startswith("## ")
    assert rec["取得元"] == "__NEXT_DATA__"
    assert rec["掲載終了日"] == ""  # このサイトの JSON-LD には validThrough が無かった


def test_detail_second_job():
    rec = P.parse_detail_page(read("detail_jkacc72fb737ccefa9.html"))
    for col in REQUIRED:
        assert rec.get(col), col
    jd = job_data("detail_jkacc72fb737ccefa9.html")
    assert rec["仕事内容"] == jd["jobDescriptionContent"]
    assert rec["仕事内容"].rstrip().endswith("マンツーマンで丁寧に教えますのでご安心ください！")
    assert rec["雇用形態"] == "正社員"
    assert rec["試用期間"].startswith("試用期間あり")
    assert "雇用保険" in rec["加入保険"]
    assert rec["応募について"].startswith("選考スケジュール")
    assert rec["企業HP"] == "https://takasaki-tksys.co.jp"
    assert rec["勤務環境"].startswith("受動喫煙防止措置")


def test_detail_dom_fallback():
    rec = P.parse_detail_page(read("detail_jk8e34b29a6d96ee46_dom_only.html"))
    assert rec["取得元"] == "DOM/JSON-LD"
    assert rec["求人ID"] == "jk8e34b29a6d96ee46"
    assert rec["URL"] == "https://next.rikunabi.com/viewjob/jk8e34b29a6d96ee46/"
    assert rec["求人タイトル"] == "エアコンの電気工事スタッフ"
    assert rec["会社名"] == "株式会社イデオーク"
    assert "ひと通りの対応ができるようになります" in rec["仕事内容"]
    assert "幹部候補採用" in rec["応募資格"]
    assert "月給アベレージ100万" in rec["給与詳細"]
    assert rec["休日休暇"] and rec["福利厚生"] and rec["勤務時間"]
    assert rec["掲載開始日"] == "2026-11-26"


def test_session_page_detected():
    with pytest.raises(P.SessionPage):
        P.parse_detail_page(read("session_destroy.html"))
    with pytest.raises(P.SessionPage):
        P.parse_list_page(read("session_destroy.html"))


def test_block_page_detected():
    html = "<html><head><title>Access Denied</title></head><body>reCAPTCHA</body></html>"
    with pytest.raises(P.BlockedPage):
        P.parse_detail_page(html)


def test_detail_without_body_is_error():
    with pytest.raises(P.ParseError):
        P.parse_detail_page("<html><body><h1>x</h1></body></html>")


# ---------------- URL ----------------
def test_urls():
    assert P.search_url_for_keyword("電気工事") == \
        "https://next.rikunabi.com/job_search/kw/%E9%9B%BB%E6%B0%97%E5%B7%A5%E4%BA%8B/"
    u = P.with_cursor("https://next.rikunabi.com/job_search/kw/a/?emp=x&cursor=OLD", "AB+/=")
    assert P.cursor_of(u) == "AB+/="
    assert "emp=x" in u and "OLD" not in u
    assert P.strip_cursor(u) == "https://next.rikunabi.com/job_search/kw/a/?emp=x"
    assert P.job_id_from_url("https://next.rikunabi.com/viewjob/jk8e34b29a6d96ee46/") == "jk8e34b29a6d96ee46"


# ---------------- 通し(オフライン) ----------------
def test_offline_end_to_end(tmp_path):
    out = tmp_path / "out"
    code = collect.main(["--keyword", "電気工事", "--keyword", "電気工事士",
                         "--offline-fixtures", str(FX), "--out", str(out)])
    assert code == 1  # 表示総数との差・詳細失敗があるので警告終了
    recs = [json.loads(x) for x in (out / "jobs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["求人ID"] for r in recs] == ["jk8e34b29a6d96ee46", "jkacc72fb737ccefa9"]
    assert recs[0]["検索キーワード"] == "電気工事 | 電気工事士"
    assert (out / recs[0]["rawファイル"]).exists()
    assert (out / "jobs.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    failed = (out / "failed_urls.txt").read_text(encoding="utf-8").splitlines()
    assert len(failed) == 3
    log = (out / "run_log.txt").read_text(encoding="utf-8")
    assert "表示総数 1777以上" in log and "警告" in log

    from openpyxl import load_workbook
    ws = load_workbook(out / "jobs.xlsx").active
    header = [c.value for c in ws[1]]
    assert header == P.OUTPUT_COLUMNS
    assert ws.cell(2, header.index("URL") + 1).hyperlink.target.startswith("https://next.rikunabi.com/viewjob/")
    assert ws.cell(2, header.index("rawファイル") + 1).hyperlink.target == "raw/jk8e34b29a6d96ee46.html"

    # 再開: 取得済みはスキップし、レコードは保たれる
    code2 = collect.main(["--keyword", "電気工事", "--offline-fixtures", str(FX), "--out", str(out), "--resume"])
    assert code2 == 1
    recs2 = [json.loads(x) for x in (out / "jobs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(recs2) == 2
    assert recs2[0]["取得日時"] == recs[0]["取得日時"]


def test_raw_json_format(tmp_path):
    out = tmp_path / "o"
    collect.main(["--keyword", "電気工事", "--offline-fixtures", str(FX), "--out", str(out), "--raw-format", "json"])
    raw = json.loads((out / "raw" / "jk8e34b29a6d96ee46.json").read_text(encoding="utf-8"))
    assert raw["next_data"]["props"]["pageProps"]["data"]["jobData"]["indeedJobKey"] == "8e34b29a6d96ee46"


def test_xlsx_cell_limit(tmp_path):
    long = "あ" * 40000
    recs = [{"求人ID": "jkx", "URL": "https://next.rikunabi.com/viewjob/jkx/", "仕事内容": long, "rawファイル": "raw/jkx.html"}]
    n = collect.write_xlsx(tmp_path / "a.xlsx", recs)
    collect.write_csv(tmp_path / "a.csv", recs)
    assert n == 1
    assert long in (tmp_path / "a.csv").read_text(encoding="utf-8-sig")
