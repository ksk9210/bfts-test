"""リクナビNEXT の求人を検索条件で集めて CSV / XLSX / JSONL に保存する。

使い方は README.md を参照。  python collect.py --help
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import parser as P
from fetchers import NotFound, StopCrawl, TransientError, make_fetcher

MAX_RETRIES = 3
BACKOFF_BASE = 5.0       # 秒。5, 10, 20 と倍々で待つ
EXCEL_CELL_LIMIT = 32767


# ---------------------------------------------------------------------------
# ログ
# ---------------------------------------------------------------------------
class RunLog:
    def __init__(self, path: Path):
        self.path = path
        self.f = open(path, "a", encoding="utf-8")

    def __call__(self, msg: str = ""):
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}" if msg else ""
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()

    def close(self):
        self.f.close()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 取得(待ち時間・リトライ込み)
# ---------------------------------------------------------------------------
class Crawler:
    def __init__(self, fetcher, interval: float, log: RunLog, offline: bool = False):
        self.fetcher = fetcher
        self.interval = interval
        self.log = log
        self.offline = offline
        self._last = 0.0

    def _wait(self):
        if self.offline:
            return
        lo, hi = self.interval * 0.75, self.interval * 1.25
        target = random.uniform(lo, hi)
        elapsed = time.monotonic() - self._last
        if elapsed < target:
            time.sleep(target - elapsed)

    def get(self, url: str, parse):
        """url を取得して parse(html, final_url) の結果を返す。

        一時的な失敗は最大3回まで指数バックオフで再試行する。
        403/429/検知画面は StopCrawl を投げて呼び出し元で止める。
        """
        last_err = None
        for attempt in range(MAX_RETRIES):
            self._wait()
            try:
                res = self.fetcher.fetch(url)
                self._last = time.monotonic()
                try:
                    return res, parse(res.html, res.url)
                except P.BlockedPage as e:
                    raise StopCrawl(f"{e}: {url}") from e
                except P.SessionPage as e:
                    raise TransientError(f"セッション初期化ページのまま: {url}") from e
            except (TransientError, P.ParseError) as e:
                self._last = time.monotonic()
                last_err = e
                if attempt < MAX_RETRIES - 1:
                    wait = BACKOFF_BASE * (2 ** attempt)
                    self.log(f"  再試行 {attempt + 1}/{MAX_RETRIES - 1} ({wait:.0f}秒後): {e}")
                    if not self.offline:
                        time.sleep(wait)
        raise last_err


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
_ILLEGAL_XLSX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def write_jsonl(path: Path, records: list[dict]):
    tmp = path.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(path)


def write_csv(path: Path, records: list[dict]):
    cols = P.OUTPUT_COLUMNS
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", quoting=csv.QUOTE_ALL)
        w.writeheader()
        for r in records:
            w.writerow({c: r.get(c, "") for c in cols})


def write_xlsx(path: Path, records: list[dict]) -> int:
    """XLSX を書く。Excel のセル上限(32,767文字)を超えた本文の件数を返す。"""
    from openpyxl import Workbook
    from openpyxl.styles import Border, Font, Side

    cols = P.OUTPUT_COLUMNS
    wb = Workbook()
    ws = wb.active
    ws.title = "jobs"
    ws.append(cols)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.border = Border(bottom=Side(style="thin"))
    ws.freeze_panes = "A2"
    truncated = 0
    url_i, raw_i = cols.index("URL") + 1, cols.index("rawファイル") + 1
    for row_i, r in enumerate(records, start=2):
        for col_i, c in enumerate(cols, start=1):
            v = r.get(c, "")
            v = "" if v is None else str(v)
            v = _ILLEGAL_XLSX.sub("", v)
            if len(v) > EXCEL_CELL_LIMIT:
                note = "…(Excelのセル上限で途中まで。全文は jobs.csv / jobs.jsonl)"
                v = v[: EXCEL_CELL_LIMIT - len(note)] + note
                truncated += 1
            cell = ws.cell(row=row_i, column=col_i, value=v)
            if col_i == url_i and v:
                cell.hyperlink = v
                cell.style = "Hyperlink"
            elif col_i == raw_i and v:
                cell.hyperlink = v  # jobs.xlsx からの相対パス
                cell.style = "Hyperlink"
    widths = {"求人ID": 20, "URL": 45, "求人タイトル": 40, "会社名": 28, "仕事内容": 60, "応募資格": 60}
    from openpyxl.utils import get_column_letter
    for i, c in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(c, 18)
    wb.save(path)
    return truncated


# ---------------------------------------------------------------------------
# 本体
# ---------------------------------------------------------------------------
def build_targets(args) -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    kws = list(args.keyword or [])
    if args.keywords_file:
        for line in Path(args.keywords_file).read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                kws.append(line)
    for kw in kws:
        targets.append((kw, P.search_url_for_keyword(kw)))
    for u in args.search_url or []:
        targets.append((u, P.strip_cursor(u)))
    seen, out = set(), []
    for label, url in targets:
        if url not in seen:
            seen.add(url)
            out.append((label, url))
    return out


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "_", s)
    return s[:60] or "search"


# 一覧カード(求人ID -> カードJSON)。詳細レコードに参考情報として添える。
crawler_cards: dict[str, dict] = {}


def collect_list(crawler: Crawler, label: str, start_url: str, out: Path, args, log: RunLog,
                 pass_no: int) -> dict:
    """検索結果を最後のページまでたどり、求人IDを順序付きで返す。"""
    info = {"label": label, "url": start_url, "total": None, "total_type": None,
            "ids": [], "pages": 0, "stopped_reason": ""}
    url = start_url
    seen: set[str] = set()
    last_page = -1
    list_dir = out / "raw" / "lists"
    list_dir.mkdir(parents=True, exist_ok=True)
    while True:
        if info["pages"] >= args.max_pages:
            info["stopped_reason"] = f"--max-pages {args.max_pages} に達した"
            break
        res, page = crawler.get(url, lambda html, u: (P.parse_list_page(html), P.extract_next_data(html)))
        lp, nd = page
        info["pages"] += 1
        if nd is not None:
            snap = list_dir / f"{safe_name(label)}_pass{pass_no}_p{info['pages']:03d}.json"
            snap.write_text(json.dumps({"url": url, "fetched_at": now_iso(),
                                        "next_data": P.trim_list_next_data(nd)}, ensure_ascii=False),
                            encoding="utf-8")
        if lp.is_bot:
            raise StopCrawl(f"サイトがこのアクセスをボットと判定しました(isBot=true): {url}")
        if lp.total_count is not None:
            info["total"] = max(info["total"] or 0, lp.total_count)
            info["total_type"] = lp.total_count_type
        new = [i for i in lp.job_ids if i not in seen]
        for i in new:
            seen.add(i)
            info["ids"].append(i)
        crawler_cards.update(lp.cards)
        log(f"  {label} p{(lp.current_page if lp.current_page is not None else '?')}: "
            f"{len(lp.job_ids)}件(新規{len(new)}) 累計{len(info['ids'])} / 表示総数 {info['total']}"
            f"{'以上' if info['total_type'] == 'AT_LEAST' else ''}")
        if args.max_jobs and len(info["ids"]) >= args.max_jobs:
            info["stopped_reason"] = f"--max-jobs {args.max_jobs} に達した"
            break
        if not lp.job_ids:
            info["stopped_reason"] = "求人0件のページで終了"
            break
        if not lp.next_cursor:
            info["stopped_reason"] = "次ページなし(最終ページ)"
            break
        if lp.current_page is not None:
            if lp.current_page <= last_page:
                info["stopped_reason"] = "ページ番号が進まないため停止"
                break
            last_page = lp.current_page
        url = P.with_cursor(start_url, lp.next_cursor)
    return info


def load_existing(path: Path) -> dict[str, dict]:
    recs: dict[str, dict] = {}
    if not path.exists():
        return recs
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("求人ID"):
                recs[r["求人ID"]] = r
    return recs


def merge_keywords(old: str, new: list[str]) -> str:
    items = [x for x in (old or "").split(" | ") if x]
    for k in new:
        if k not in items:
            items.append(k)
    return " | ".join(items)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="リクナビNEXT の検索結果をたどって求人詳細を保存します。")
    ap.add_argument("--keyword", action="append", help="検索キーワード(複数指定可)")
    ap.add_argument("--keywords-file", help="キーワードを1行1つ書いたテキストファイル(UTF-8)")
    ap.add_argument("--search-url", action="append",
                    help="ブラウザで条件を指定した検索結果URLをそのまま渡す(複数指定可)")
    ap.add_argument("--max-jobs", type=int, default=0, help="検索条件ごとの取得上限(0=無制限)")
    ap.add_argument("--max-pages", type=int, default=200, help="検索条件ごとの一覧ページ上限(安全装置)")
    ap.add_argument("--list-passes", type=int, default=1,
                    help="一覧を何周たどるか。並び順が毎回少し変わり取りこぼしが出るため、"
                         "件数が合わないときに 2 以上を指定する")
    ap.add_argument("--out", default="out", help="出力フォルダ(既定: out)")
    ap.add_argument("--interval", type=float, default=4.0,
                    help="アクセス間隔の目安(秒)。実際は ±25%% の範囲でばらつかせる(既定4 → 3〜5秒)")
    ap.add_argument("--resume", action="store_true", help="出力フォルダの jobs.jsonl にある求人は取得しない")
    ap.add_argument("--engine", choices=["playwright", "http"], default="playwright")
    ap.add_argument("--headed", action="store_true", help="ブラウザ画面を表示して動かす(playwright のみ)")
    ap.add_argument("--raw-format", choices=["html", "json"], default="html",
                    help="raw の保存形式。html=ページHTML全体 / json=埋め込みJSON(__NEXT_DATA__)のみ")
    ap.add_argument("--offline-fixtures", help="保存済みフィクスチャで動作確認する(ネットに出ない)")
    args = ap.parse_args(argv)

    targets = build_targets(args)
    if not targets:
        ap.error("--keyword / --keywords-file / --search-url のどれかを指定してください")
    if args.interval < 1.0 and not args.offline_fixtures:
        ap.error("--interval は 1 秒以上にしてください")

    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    jsonl_path = out / "jobs.jsonl"
    log = RunLog(out / "run_log.txt")
    started = now_iso()
    log("=" * 60)
    log(f"開始 {started}  engine={'offline' if args.offline_fixtures else args.engine}  "
        f"interval≈{args.interval}s  resume={args.resume}  list_passes={args.list_passes}")
    for label, url in targets:
        log(f"検索条件: {label}  {url}")

    existing = load_existing(jsonl_path) if args.resume else {}
    if not args.resume and jsonl_path.exists():
        jsonl_path.replace(out / f"jobs.previous_{datetime.now():%Y%m%d_%H%M%S}.jsonl")
    if existing:
        log(f"再開: 取得済み {len(existing)} 件はスキップします")

    records: dict[str, dict] = dict(existing)
    id_keywords: dict[str, list[str]] = {}
    order: list[str] = list(existing.keys())
    list_infos: list[dict] = []
    failures: list[tuple[str, str]] = []
    stop_reason = ""
    xlsx_truncated = 0
    fetched_now = 0

    fetcher = make_fetcher(args.engine, headed=args.headed, offline_dir=args.offline_fixtures)
    crawler = Crawler(fetcher, args.interval, log, offline=bool(args.offline_fixtures))
    try:
        # 1) 一覧
        for label, url in targets:
            union: list[str] = []
            agg = None
            for pass_no in range(1, args.list_passes + 1):
                log(f"[一覧] {label} ({pass_no}周目)")
                info = collect_list(crawler, label, url, out, args, log, pass_no)
                for i in info["ids"]:
                    if i not in union:
                        union.append(i)
                if agg is None:
                    agg = info
                else:
                    agg["total"] = max(agg["total"] or 0, info["total"] or 0)
                    agg["pages"] += info["pages"]
                    agg["stopped_reason"] = info["stopped_reason"]
                log(f"  {pass_no}周目終了: {info['stopped_reason']}  この周 {len(info['ids'])}件 / 累計 {len(union)}件")
            if args.max_jobs:
                union = union[: args.max_jobs]
            agg["ids"] = union
            list_infos.append(agg)
            for i in union:
                id_keywords.setdefault(i, [])
                if label not in id_keywords[i]:
                    id_keywords[i].append(label)
                if i not in order:
                    order.append(i)

        # 2) 詳細
        todo = [i for i in order if i in id_keywords and i not in existing]
        log(f"[詳細] 取得対象 {len(todo)} 件(取得済みスキップ {len([i for i in id_keywords if i in existing])} 件)")
        with open(jsonl_path, "a", encoding="utf-8") as jf:
            for n, jid in enumerate(todo, start=1):
                url = P.detail_url(jid)
                try:
                    res, rec = crawler.get(url, lambda html, u: P.parse_detail_page(html, u))
                except NotFound as e:
                    failures.append((url, f"見つからない(掲載終了の可能性): {e}"))
                    log(f"  ({n}/{len(todo)}) 失敗 {url}: {e}")
                    continue
                except (TransientError, P.ParseError) as e:
                    failures.append((url, str(e)))
                    log(f"  ({n}/{len(todo)}) 失敗 {url}: {e}")
                    continue
                rec["求人ID"] = rec.get("求人ID") or jid
                if rec["求人ID"] != jid:
                    log(f"  注意: 要求ID {jid} と詳細ページのID {rec['求人ID']} が違います(詳細側を採用)")
                raw_rel = Path("raw") / f"{rec['求人ID']}.{args.raw_format}"
                if args.raw_format == "json" and P.extract_next_data(res.html):
                    (out / raw_rel).write_text(json.dumps(
                        {"url": res.url, "fetched_at": now_iso(),
                         "next_data": P.extract_next_data(res.html)}, ensure_ascii=False), encoding="utf-8")
                else:
                    raw_rel = Path("raw") / f"{rec['求人ID']}.html"
                    (out / raw_rel).write_text(res.html, encoding="utf-8")
                rec["取得日時"] = now_iso()
                rec["検索キーワード"] = merge_keywords("", id_keywords.get(jid, []))
                rec["rawファイル"] = raw_rel.as_posix()
                if jid in crawler_cards:
                    rec["_一覧カード"] = P.list_card_summary(crawler_cards[jid])
                records[rec["求人ID"]] = rec
                if jid != rec["求人ID"]:
                    id_keywords[rec["求人ID"]] = id_keywords.get(jid, [])
                jf.write(json.dumps(rec, ensure_ascii=False) + "\n")
                jf.flush()
                fetched_now += 1
                if n % 20 == 0 or n == len(todo):
                    log(f"  ({n}/{len(todo)}) 取得 {fetched_now} 件 / 失敗 {len(failures)} 件")
    except StopCrawl as e:
        stop_reason = str(e)
        log(f"!! 停止: {stop_reason}")
        log("!! 回避は行いません。時間をおくか、アクセス間隔を広げて --resume で再開してください。")
    except (TransientError, P.ParseError, NotFound) as e:
        stop_reason = f"一覧ページの取得に失敗しました: {e}"
        log(f"!! 停止: {stop_reason}")
    except KeyboardInterrupt:
        stop_reason = "利用者による中断 (Ctrl+C)"
        log(f"!! 停止: {stop_reason}")
    finally:
        fetcher.close()

    # 3) まとめ(再開分も含めてキーワードを併記)
    for jid, kws in id_keywords.items():
        if jid in records:
            records[jid]["検索キーワード"] = merge_keywords(records[jid].get("検索キーワード", ""), kws)
    final = [records[i] for i in dict.fromkeys(order + list(records.keys())) if i in records]
    write_jsonl(jsonl_path, final)
    write_csv(out / "jobs.csv", final)
    try:
        xlsx_truncated = write_xlsx(out / "jobs.xlsx", final)
    except PermissionError:
        log("!! jobs.xlsx に書き込めません(Excel で開いたままの可能性)。CSV/JSONL は保存済みです。")
    if failures:
        with open(out / "failed_urls.txt", "w", encoding="utf-8") as f:
            for u, reason in failures:
                f.write(f"{u}\t{reason}\n")

    # 4) 件数の突き合わせ
    log("-" * 60)
    log("件数の突き合わせ")
    warn = False
    for info in list_infos:
        total = info["total"]
        suffix = "以上" if info["total_type"] == "AT_LEAST" else ""
        got_ids = info["ids"]
        got_detail = sum(1 for i in got_ids if i in records)
        log(f"  {info['label']}: 表示総数 {total}{suffix} / 一覧で得たID {len(got_ids)} / 詳細取得済み {got_detail}"
            f"  ({info['pages']}ページ, 終了理由: {info['stopped_reason']})")
        if total is not None and not args.max_jobs and len(got_ids) < total:
            warn = True
            log(f"  !! 警告: 一覧で得たIDが表示総数より {total - len(got_ids)} 件少ない。"
                f"--resume --list-passes 2 で再実行すると埋まることがあります。")
        if got_detail < len(got_ids):
            warn = True
            log(f"  !! 警告: 詳細を取れていない求人が {len(got_ids) - got_detail} 件あります(failed_urls.txt)。")
    log(f"今回取得 {fetched_now} 件 / 出力合計 {len(final)} 件 / 失敗 {len(failures)} 件")
    for u, reason in failures:
        log(f"  失敗URL: {u}  {reason}")
    if xlsx_truncated:
        log(f"注意: Excel のセル上限を超えた本文が {xlsx_truncated} セルあり、jobs.xlsx では途中までです。")
    if stop_reason:
        log(f"停止理由: {stop_reason}")
    log(f"終了 {now_iso()}  (開始 {started})")
    log.close()
    if stop_reason:
        return 2
    return 1 if warn else 0


if __name__ == "__main__":
    sys.exit(main())
