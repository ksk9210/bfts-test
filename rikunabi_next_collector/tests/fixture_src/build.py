"""Build HTML fixtures from data captured in the built-in browser (2026-12-03).

The __NEXT_DATA__ content is what the site returned, trimmed (searchConditionData,
similarJobs, most internalLinks dropped; list cut to 5 cards). The surrounding HTML is
a reduced skeleton that keeps the real tag/class structure observed on the page.
"""
import copy
import html
import json
import sys
from pathlib import Path

SRC = Path(__file__).parent
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


def nd_script(nd):
    s = json.dumps(nd, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script id="__NEXT_DATA__" type="application/json">{s}</script>'


# ---------- list ----------
lst = json.loads((SRC / "list_p0.json").read_text(encoding="utf-8"))
cards = lst["props"]["pageProps"]["data"]["jobCards"]
anchors = "\n".join(
    f'<a href="/viewjob/jk{c["indeedJobKey"]}/" class="styles_link__x"></a>' for c in cards
)
count_span = (
    '<span class="styles_countN0300__SUSq3"><span style="color:var(--StaticText-Main-Primary)" '
    'class="styles_bodyText__KY7__ styles_countValueN0300__aMcGx" data-theme="md-bold" '
    'data-textalign="center">1,777</span><span style="color:var(--StaticText-Main-Primary)" '
    'class="styles_bodyText__KY7__" data-theme="sm-bold" data-textalign="center">件以上</span></span>'
)
list_html = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8">
<title>電気工事の転職・求人情報｜リクナビNEXTで転職</title></head><body>
<!-- fixture: captured 2026-12-03 from https://next.rikunabi.com/job_search/kw/電気工事/ (trimmed to 5 cards) -->
<div id="__next">{count_span}
{anchors}
</div>{nd_script(lst)}</body></html>"""
(OUT / "list_kw_denkikouji_p0.html").write_text(list_html, encoding="utf-8")

# synthetic last page (structure copied from p0, contents emptied)
p1 = copy.deepcopy(lst)
d1 = p1["props"]["pageProps"]["data"]
d1["jobCards"] = []
d1["pageInfo"] = {"currentPage": 1, "prevPages": [{"pageNum": 0, "cursor": "FIXTURE_CURSOR_0"}], "nextPages": []}
d1["recordInfo"] = {"totalCount": 1777, "start": 101, "end": 100}
(OUT / "list_kw_denkikouji_p1_synthetic.html").write_text(
    "<!DOCTYPE html><html lang=\"ja\"><head><meta charset=\"utf-8\"><title>synthetic</title></head><body>"
    "<!-- synthetic fixture: last page with no cards, made from p0 structure -->"
    + nd_script(p1) + "</body></html>", encoding="utf-8")

# ---------- detail ----------
ROWS = [  # (th label, jobData key or callable)
    ("仕事内容", "jobDescriptionContent"),
    ("求めている人材", "qualificationContent"),
    ("勤務地", "workLocationNotes"),
    ("給与", lambda j: (j.get("baseSalary") or "") + "\n\n" + (j.get("salaryInfo") or "")),
    ("勤務時間", "workHours"),
    ("休日・休暇", "holidays"),
    ("待遇・福利厚生", "welfareBenefit"),
    ("その他", "other"),
    ("仕事に関するPR", "employerMessage"),
]
COMPANY_ROWS = [("社名", "companyName"), ("事業内容", "businessDetails"),
                ("本社所在地", "employerAddress"), ("代表者", "ceoName"), ("企業代表番号", "phoneNumber")]

LD_8E34 = {"@context": "https://schema.org/", "@type": "JobPosting", "title": "エアコンの電気工事スタッフ",
           "datePosted": "2026-11-26", "employmentType": "OTHER",
           "hiringOrganization": {"@type": "Organization", "name": "株式会社イデオーク",
                                  "logo": "https://next.rikunabi.com/fabicon-icon.png"},
           "identifier": {"@type": "PropertyValue", "name": "株式会社イデオーク", "value": "8e34b29a6d96ee46"},
           "directApply": True,
           "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "streetAddress": "田原本町八尾407-17",
                                                          "addressLocality": "磯城郡 田原本町", "addressRegion": "奈良県",
                                                          "addressCountry": "JP"}},
           "baseSalary": {"@type": "MonetaryAmount", "currency": "JPY",
                          "value": {"@type": "QuantitativeValue", "minValue": 500000, "maxValue": 2500000, "unitText": "MONTH"}}}


def build_detail(src_name, with_next_data=True, ld=None):
    src = json.loads((SRC / src_name).read_text(encoding="utf-8"))
    jd = src["jobData"]
    if ld is not None:
        ld = dict(ld)
        ld["description"] = "<p>" + jd["jobDescriptionContent"] + "</p>"
        ld["workHours"] = jd["workHours"]
    rows = []
    for label, key in ROWS:
        val = key(jd) if callable(key) else jd.get(key)
        if not val:
            continue
        rows.append(
            '<tr class="styles_row__DViDG styles_rowTable__kRtri"><th class="styles_title__EUdh_ styles_titleTable__glmuE">'
            f'<h3 class="styles_heading__boJOo styles_titleTableContent__0RqGK" data-theme="lg">{html.escape(label)}</h3></th>'
            f'<td class="styles_content__cGhMI"><p class="styles_bodyText__KY7__" data-theme="md-loose">{html.escape(val)}</p></td></tr>')
    comp = []
    for label, key in COMPANY_ROWS:
        val = jd.get(key)
        if not val:
            continue
        comp.append(
            '<tr class="styles_row__DViDG styles_companyInfo__7lWlf"><th class="styles_title__EUdh_">'
            f'<h3 class="styles_textAlignTitle__vuBfb"><span class="styles_bodyText__KY7__" data-theme="md-bold">{html.escape(label)}</span></h3></th>'
            f'<td class="styles_content__cGhMI"><span class="styles_bodyText__KY7__">{html.escape(val)}</span></td></tr>')
    nd = {"props": {"pageProps": {"data": {"jobData": jd, "canonical": src["canonical"]}, "status": 200}},
          "page": "/viewjob/[jobKey]", "query": {"jobKey": src["jobKey"]}, "buildId": "R7ECEtfgvxI9GRpqsqObe", "gssp": True}
    head_ld = ""
    if ld:
        head_ld = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    title = f'{jd["companyName"]}の求人・転職情報／{jd["title"]}｜リクナビNEXTで転職'
    body = (f'<h1 class="styles_heading__boJOo" data-theme="3xl">{html.escape(jd["title"])}</h1>'
            f'<section class="styles_jobContentDetailWrapper__MoaG1"><h2 class="styles_heading__boJOo">仕事概要</h2>'
            f'<table>{"".join(rows)}</table></section>'
            f'<section class="styles_jobContentDetailWrapper__MoaG1"><div class="styles_companyInfoHeader__g_PeY">'
            f'<h2 class="styles_heading__boJOo">企業情報</h2></div><table>{"".join(comp)}</table></section>')
    return (f'<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f'<link rel="canonical" href="{src["canonical"]}">{head_ld}</head><body>'
            f'<!-- fixture: captured 2026-12-03 from {src["canonical"]} (__NEXT_DATA__ trimmed, HTML skeleton reduced) -->'
            f'<div id="__next">{body}</div>{nd_script(nd) if with_next_data else ""}</body></html>'), src["jobKey"]


for name, ld in (("detail_8e34.json", LD_8E34), ("detail_acc7.json", None)):
    h, key = build_detail(name, ld=ld)
    (OUT / f"detail_{key}.html").write_text(h, encoding="utf-8")

h, key = build_detail("detail_8e34.json", with_next_data=False, ld=LD_8E34)
(OUT / f"detail_{key}_dom_only.html").write_text(
    h.replace("(__NEXT_DATA__ trimmed, HTML skeleton reduced)", "(__NEXT_DATA__ removed to test the DOM fallback)"),
    encoding="utf-8")

# session bootstrap page returned for cookie-less requests (observed 2026-12-03)
sess = {"props": {"pageProps": {"loginRedirectPath": "/", "type": "webSso", "shouldClearCache": True}},
        "page": "/session/destroy", "query": {"type": "webSso"}, "buildId": "R7ECEtfgvxI9GRpqsqObe", "gssp": True}
(OUT / "session_destroy.html").write_text(
    '<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>リクナビNEXT</title></head><body>'
    "<!-- fixture: reduced copy of the page served at /session/destroy/?type=webSso to cookie-less requests -->"
    + nd_script(sess) + "</body></html>", encoding="utf-8")

manifest = {
    "_note": "offline fixture map used by collect.py --offline-fixtures",
    "search_first_page": "list_kw_denkikouji_p0.html",
    "search_cursor_pages": {"FIXTURE_CURSOR_1": "list_kw_denkikouji_p1_synthetic.html"},
    "details": {"jk8e34b29a6d96ee46": "detail_jk8e34b29a6d96ee46.html",
                "jkacc72fb737ccefa9": "detail_jkacc72fb737ccefa9.html"},
}
(OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
print("built", sorted(p.name for p in OUT.iterdir()))
