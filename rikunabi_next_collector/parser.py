"""リクナビNEXT のページ解析。

サイト構造が変わったときに直すのはこのファイルだけ、になるようにしてある。
キー名・見出し名・URL形式などの定義はファイル冒頭の定数にまとめた。

確認済みの構造(2026-12-03 時点、内蔵ブラウザで確認):
- 検索結果: https://next.rikunabi.com/job_search/kw/<キーワード>/  1ページ100件
  __NEXT_DATA__ .props.pageProps.data に jobCards / recordInfo / pageInfo がある
  次ページは pageInfo.nextPages[].cursor を ?cursor= に付けて取得する
- 求人詳細: https://next.rikunabi.com/viewjob/jk<16桁hex>/
  __NEXT_DATA__ .props.pageProps.data.jobData に本文がすべて入っている
- Cookie を持たない最初のアクセスは /session/destroy/?type=webSso に飛ばされる
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# 定義(サイトが変わったらここを直す)
# ---------------------------------------------------------------------------
BASE_URL = "https://next.rikunabi.com"
SEARCH_URL_TEMPLATE = BASE_URL + "/job_search/kw/{kw}/"
DETAIL_URL_TEMPLATE = BASE_URL + "/viewjob/{job_id}/"
CURSOR_PARAM = "cursor"

NEXT_DATA_RE = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
JOB_ID_RE = re.compile(r"/viewjob/(jk[0-9a-f]+)/?")

# __NEXT_DATA__ 内のパス
LIST_DATA_PATH = ("props", "pageProps", "data")
DETAIL_JOB_PATH = ("props", "pageProps", "data", "jobData")
DETAIL_CANONICAL_PATH = ("props", "pageProps", "data", "canonical")
SESSION_PAGES = ("/session/destroy",)
LIST_PAGE_NAMES = ("/job_search/[[...path]]",)
DETAIL_PAGE_NAMES = ("/viewjob/[jobKey]",)

# 出力列 -> jobData のキー(先頭から順に、空でない最初の値を採用)
# 値が list のときは " / " で連結する。本文は切り詰めない。
DETAIL_FIELDS: list[tuple[str, tuple[str, ...]]] = [
    ("求人タイトル", ("title", "floatingRecruitmentTitle")),
    ("サブタイトル", ("subTitle",)),
    ("会社名", ("companyName", "employerName", "floatingCompanyName")),
    ("仕事内容", ("jobDescriptionContent", "jobOverview")),
    ("応募資格", ("qualificationContent",)),
    ("給与", ("baseSalary", "summarySalary")),
    ("給与詳細", ("salaryInfo",)),
    ("勤務地", ("summaryWorkLocation", "originalLocation", "officeAddress")),
    ("勤務地詳細", ("workLocationNotes",)),
    ("交通アクセス", ("commuteInfo", "originalAccess")),
    ("雇用形態", ("recruitmentForm",)),
    ("勤務時間", ("workHours",)),
    ("働き方", ("workStyle",)),
    ("休日休暇", ("holidays",)),
    ("福利厚生", ("welfareBenefit",)),
    ("加入保険", ("welfareInsurance",)),
    ("試用期間", ("probationaryPeriod",)),
    ("勤務環境", ("workEnvironment",)),
    ("その他", ("other",)),
    ("仕事に関するPR", ("employerMessage",)),
    ("仕事の特徴", ("preferenceTag",)),
    ("募集人数", ("positionCount",)),
    ("応募について", ("applyInfo",)),
    ("掲載開始日", ("datePublished",)),
    ("事業内容", ("businessDetails", "industry")),
    ("本社所在地", ("employerAddress",)),
    ("代表者", ("ceoName",)),
    ("企業代表番号", ("phoneNumber", "contactPhone")),
    ("企業HP", ("corporateWebsite",)),
]
# 入れ子の値
NESTED_FIELDS: list[tuple[str, tuple[str, ...]]] = [
    ("企業紹介(サイト掲載の要約)", ("companyResearch", "mdSummary")),
]
# internalLinks から取る分類ラベル(職種別の集計に使える)
LINK_LABEL_FIELDS: list[tuple[str, str]] = [
    ("職種分類", "occupations"),
    ("勤務地分類", "workLocations"),
]

# DOM フォールバック用: 詳細ページの <tr><th>見出し</th><td>本文</td></tr>
DOM_LABELS: dict[str, str] = {
    "仕事内容": "仕事内容",
    "求めている人材": "応募資格",
    "勤務地": "勤務地詳細",
    "給与": "給与詳細",
    "勤務時間": "勤務時間",
    "休日・休暇": "休日休暇",
    "待遇・福利厚生": "福利厚生",
    "その他": "その他",
    "仕事に関するPR": "仕事に関するPR",
    "仕事の特徴": "仕事の特徴",
    "募集人数": "募集人数",
    "社名": "会社名",
    "事業内容": "事業内容",
    "本社所在地": "本社所在地",
    "代表者": "代表者",
    "企業代表番号": "企業代表番号",
}

# ボット検知・アクセス制限らしき画面の判定語(本文の先頭付近だけ見る)
BLOCK_MARKERS = (
    "captcha", "recaptcha", "hcaptcha", "cf-challenge", "access denied",
    "ロボットではありません", "不正なアクセス", "アクセスが集中", "アクセスを制限",
    "しばらく時間をおいて",
)

# 出力列の順序(CSV/XLSX)。jsonl は全項目を出す。
def _build_columns() -> list[str]:
    cols = ["求人ID", "URL", "取得日時", "検索キーワード"]
    for c, _ in DETAIL_FIELDS:
        cols.append(c)
        if c == "掲載開始日":
            cols.append("掲載終了日")  # JSON-LD に validThrough があるときだけ入る
    cols += [c for c, _ in NESTED_FIELDS]
    cols += [c for c, _ in LINK_LABEL_FIELDS]
    cols += ["取得元", "rawファイル"]
    return cols


OUTPUT_COLUMNS = _build_columns()


# ---------------------------------------------------------------------------
# 例外とデータ型
# ---------------------------------------------------------------------------
class ParseError(Exception):
    pass


class BlockedPage(Exception):
    """ボット検知・アクセス制限らしき画面。回避はせず停止に使う。"""


class SessionPage(Exception):
    """Cookie 未設定時のセッション初期化ページ (/session/destroy)。"""


@dataclass
class ListPage:
    job_ids: list[str]
    cards: dict[str, dict]
    total_count: int | None
    total_count_type: str | None  # 例: "AT_LEAST" (= 画面上は「N件以上」)
    current_page: int | None
    next_cursor: str | None
    record_start: int | None = None
    record_end: int | None = None
    is_bot: bool | None = None
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 共通
# ---------------------------------------------------------------------------
def _dig(obj: Any, path: tuple[str, ...]) -> Any:
    for k in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def _to_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return " / ".join(_to_text(x) for x in v if x not in (None, ""))
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def extract_next_data(html: str) -> dict | None:
    m = NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise ParseError(f"__NEXT_DATA__ の JSON を読めません: {e}") from e


def check_page(html: str, nd: dict | None = None) -> None:
    """検知画面・セッション画面なら例外を投げる。"""
    if nd is None:
        nd = extract_next_data(html)
    if nd and nd.get("page") in SESSION_PAGES:
        raise SessionPage(nd.get("page"))
    if nd is None:
        head = html[:20000].lower()
        for mk in BLOCK_MARKERS:
            if mk.lower() in head:
                raise BlockedPage(f"検知/制限らしき画面: '{mk}' を含む")


def job_id_from_url(url: str) -> str | None:
    m = JOB_ID_RE.search(url)
    return m.group(1) if m else None


def detail_url(job_id: str) -> str:
    return DETAIL_URL_TEMPLATE.format(job_id=job_id)


def search_url_for_keyword(kw: str) -> str:
    return SEARCH_URL_TEMPLATE.format(kw=quote(kw, safe=""))


def strip_cursor(url: str) -> str:
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != CURSOR_PARAM]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), ""))


def with_cursor(search_url: str, cursor: str) -> str:
    parts = urlsplit(strip_cursor(search_url))
    q = parse_qsl(parts.query, keep_blank_values=True) + [(CURSOR_PARAM, cursor)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), ""))


def cursor_of(url: str) -> str | None:
    for k, v in parse_qsl(urlsplit(url).query):
        if k == CURSOR_PARAM:
            return v
    return None


# ---------------------------------------------------------------------------
# 検索結果ページ
# ---------------------------------------------------------------------------
def parse_list_page(html: str) -> ListPage:
    nd = extract_next_data(html)
    check_page(html, nd)
    data = _dig(nd, LIST_DATA_PATH) if nd else None
    if not isinstance(data, dict) or "jobCards" not in data:
        # 埋め込みJSONが無い/形が違う: リンクだけ拾う(件数やページ送りは分からない)
        ids = _ids_from_links(html)
        if not ids:
            raise ParseError("検索結果ページに jobCards も求人リンクも見つかりません")
        return ListPage(job_ids=ids, cards={}, total_count=None, total_count_type=None,
                        current_page=None, next_cursor=None, extra={"fallback": "links"})

    cards: dict[str, dict] = {}
    ids: list[str] = []
    for c in data.get("jobCards") or []:
        key = c.get("indeedJobKey")
        if not key:
            continue
        jid = "jk" + key
        if jid not in cards:
            ids.append(jid)
        cards[jid] = c

    rec = data.get("recordInfo") or {}
    pinfo = data.get("pageInfo") or {}
    cur = pinfo.get("currentPage")
    next_cursor = None
    for p in pinfo.get("nextPages") or []:
        if cur is not None and p.get("pageNum") == cur + 1:
            next_cursor = p.get("cursor")
            break
    return ListPage(
        job_ids=ids, cards=cards,
        total_count=rec.get("totalCount"),
        total_count_type=data.get("estimatedTotalResultsCountType"),
        current_page=cur, next_cursor=next_cursor,
        record_start=rec.get("start"), record_end=rec.get("end"),
        is_bot=data.get("isBot"),
    )


def _ids_from_links(html: str) -> list[str]:
    seen, out = set(), []
    for m in JOB_ID_RE.finditer(html):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            out.append(m.group(1))
    return out


# ---------------------------------------------------------------------------
# 求人詳細ページ
# ---------------------------------------------------------------------------
def parse_detail_page(html: str, url: str | None = None) -> dict:
    """詳細ページから項目を取り出す。戻り値は {列名: 文字列} と "_source"。

    まず __NEXT_DATA__ の jobData を使う。無ければ JSON-LD と DOM の表から拾う。
    """
    nd = extract_next_data(html)
    check_page(html, nd)
    jd = _dig(nd, DETAIL_JOB_PATH) if nd else None
    rec: dict[str, Any] = {}
    if isinstance(jd, dict) and jd:
        rec = _from_job_data(jd)
        canonical = _dig(nd, DETAIL_CANONICAL_PATH)
        rec["URL"] = canonical or url or ""
        key = jd.get("indeedJobKey")
        rec["求人ID"] = ("jk" + key) if key else (job_id_from_url(rec["URL"]) or "")
        rec["取得元"] = "__NEXT_DATA__"
        ld = _json_ld_job(BeautifulSoup(html, "html.parser"))
        rec["掲載終了日"] = _to_text(ld.get("validThrough")) if ld else ""
    else:
        rec = _from_dom(html)
        rec["URL"] = rec.get("URL") or url or ""
        rec["求人ID"] = rec.get("求人ID") or job_id_from_url(rec["URL"]) or ""
        rec["取得元"] = "DOM/JSON-LD"
    if not rec.get("仕事内容") and not rec.get("応募資格"):
        raise ParseError("仕事内容・応募資格のどちらも取れませんでした")
    return rec


def _from_job_data(jd: dict) -> dict:
    rec: dict[str, Any] = {}
    for col, keys in DETAIL_FIELDS:
        val = ""
        for k in keys:
            t = _to_text(jd.get(k))
            if t.strip():
                val = t
                break
        rec[col] = val
    for col, path in NESTED_FIELDS:
        rec[col] = _to_text(_dig(jd, path))
    links = jd.get("internalLinks") or {}
    for col, k in LINK_LABEL_FIELDS:
        rec[col] = " / ".join(x.get("label", "") for x in (links.get(k) or []) if x.get("label"))
    return rec


def _json_ld_job(soup: BeautifulSoup) -> dict:
    for s in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            d = json.loads(s.string or "")
        except json.JSONDecodeError:
            continue
        for item in d if isinstance(d, list) else [d]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def _from_dom(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    rec: dict[str, Any] = {col: "" for col, _ in DETAIL_FIELDS}
    rec["掲載終了日"] = ""
    for col, _ in NESTED_FIELDS:
        rec[col] = ""
    for col, _ in LINK_LABEL_FIELDS:
        rec[col] = ""
    for tr in soup.find_all("tr"):
        th, td = tr.find("th"), tr.find("td")
        if not th or not td:
            continue
        label = th.get_text(" ", strip=True)
        col = DOM_LABELS.get(label)
        if col and not rec.get(col):
            rec[col] = td.get_text("\n", strip=False).strip()
    ld = _json_ld_job(soup)
    if ld:
        if not rec.get("仕事内容") and ld.get("description"):
            rec["仕事内容"] = BeautifulSoup(ld["description"], "html.parser").get_text("\n").strip()
        rec["求人タイトル"] = rec.get("求人タイトル") or ld.get("title", "")
        org = ld.get("hiringOrganization") or {}
        rec["会社名"] = rec.get("会社名") or org.get("name", "")
        rec["掲載開始日"] = rec.get("掲載開始日") or ld.get("datePosted", "")
        if ld.get("validThrough"):
            rec["掲載終了日"] = ld["validThrough"]
        if not rec.get("勤務時間") and ld.get("workHours"):
            rec["勤務時間"] = ld["workHours"]
        ident = (ld.get("identifier") or {}).get("value")
        if ident:
            rec["求人ID"] = "jk" + ident
    if not rec.get("求人タイトル"):
        h1 = soup.find("h1")
        rec["求人タイトル"] = h1.get_text(strip=True) if h1 else ""
    link = soup.find("link", rel="canonical")
    if link and link.get("href"):
        rec["URL"] = link["href"]
    return rec


def list_card_summary(card: dict) -> dict:
    """一覧カードの要約(詳細取得に失敗したときの参考情報として jsonl に残す)。"""
    return {
        "title": card.get("title"),
        "companyName": card.get("companyName"),
        "salary": card.get("salary"),
        "location": card.get("location"),
        "jobType": card.get("jobType"),
        "isHasGroupKey": card.get("isHasGroupKey"),
    }


def trim_list_next_data(nd: dict) -> dict:
    """検索結果の __NEXT_DATA__ から巨大なマスタ(searchConditionData, 約2MB)を除いたもの。"""
    nd = json.loads(json.dumps(nd))
    data = _dig(nd, LIST_DATA_PATH)
    if isinstance(data, dict):
        data.pop("searchConditionData", None)
    return nd
