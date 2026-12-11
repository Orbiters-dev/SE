# -*- coding: utf-8 -*-
"""TTS JP 운영 대시보드(메타몽 /tiktokshop) 데이터 빌더 — 2026-12-11

읽는 것 (광고·샵 설정은 바꾸지 않음):
  - data/tts_jp_videos.json   : tools/tts_jp_gmvmax_collect.py 산출 (우리 상품 달린 영상 + 영상별 일별 성과)
  - 샵 API 가게 일별 성과        : /analytics/202405/shop/performance (노출·상품 페이지 조회·방문 경로·주문)
  - data/tts_jp_ads.json      : 광고 상태 기록 (tiktok-ads MCP로 읽은 값 — 캠페인 생기기 전엔 손으로 갱신)
  - data/tts_jp_creators.json : 셀러센터·광고 관리자 화면에서 읽은 어필리에이트 기록
  - 트래커 「TTS GMV Max 소재」 탭의 투입일·상태 칸 (사람이 쓰는 결정 기록)

쓰는 것:
  - meta-app/lib/tts/jp-ops-seed.json (메타몽 화면이 읽음)
  - --write-sheet : 같은 탭에 영상 행을 갱신. 투입일·상태 칸은 이미 적힌 값을 절대 덮지 않음.
                    이번 수집 기간에서 빠진 옛 영상 행도 지우지 않고 그대로 둠.
  - --update-app  : meta-app 에서 vercel --prod (collect_rpp_daily.py 와 같은 방식)

사용: python tools/tts_jp_dash_build.py [--write-sheet] [--update-app]
"""
import argparse, json, os, subprocess, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from tts_jp_gmvmax_collect import Shop  # noqa: E402  (서명·토큰 갱신 재사용)

JST = timezone(timedelta(hours=9))
SCHEMA_VERSION = 1
VIDEOS_JSON = ROOT / "data" / "tts_jp_videos.json"
ADS_JSON = ROOT / "data" / "tts_jp_ads.json"
CREATORS_JSON = ROOT / "data" / "tts_jp_creators.json"
SEED = ROOT / "meta-app" / "lib" / "tts" / "jp-ops-seed.json"
SHOP_START = "2026-11-05"            # JP 샵 상품 등록·첫 영상 게시일

SHEET_ID = "13S1cST2ukuNNHNUmyXAr1HuaYPsuuK_EfUQ10IWIQsE"   # JP Influencer Tracker
SHEET_TAB = "TTS GMV Max 소재"                               # gid 1522443086 (2026-12-09 생성)
SHEET_HEADER = ["video_id", "크리에이터", "게시일시(JST)", "상품", "72h 조회", "72h CTR", "72h GMV",
                "투입일", "광고비(KRW)", "광고 매출", "ROI", "상태", "갱신시각"]
KEEP_COLS = ("투입일", "상태")       # 사람이 쓰는 칸 — 빌더는 읽기만

# GMV Max 캠페인 상품 (2026-12-10 세은 확정: 스텐 300 · PPSU 300(¥3,600) · PPSU 200)
CAMPAIGN_PRODUCTS = {
    "1738386018066728105": "스텐 300",
    "1738383330687550633": "PPSU 300",
    "1738380529769481385": "PPSU 200",
}


def short_product(name):
    n = name or ""
    if "ワンタッチ" in n:
        return "원터치 PPSU 300"
    size = "300" if "300" in n else ("200" if "200" in n else "")
    if "ステンレス" in n:
        return f"스텐 {size}".strip()
    if "PPSU" in n:
        return f"PPSU {size}".strip()
    return n[:20]


def load_json(path, required=True):
    if not path.exists():
        if required:
            raise RuntimeError(f"없음: {path}")
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def amount(x):
    if isinstance(x, dict):
        x = x.get("amount")
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def shop_daily(today):
    """가게 일별 성과. 실패하면 예외 — 화면에 옛 값이 새 값처럼 보이지 않게."""
    shop = Shop()
    r = shop.get("/analytics/202405/shop/performance",
                 {"shop_cipher": shop.shop_cipher(), "start_date_ge": SHOP_START,
                  "end_date_lt": today.isoformat(), "granularity": "1D", "currency": "LOCAL"})
    ints = ((r or {}).get("performance") or {}).get("intervals") or []
    if not ints:
        raise RuntimeError("가게 일별 성과가 비어 있음")
    out = []
    for it in ints:
        vb = {b.get("type"): int(amount(b.get("amount")) or 0)
              for b in it.get("avg_product_page_visitor_breakdowns") or []}
        out.append({
            "date": it.get("start_date"),
            "impressions": int(it.get("product_impressions") or 0),
            "page_views": int(it.get("product_page_views") or 0),
            "visitors": int(it.get("avg_product_page_visitors") or 0),
            "v_video": vb.get("VIDEO", 0),
            "v_card": vb.get("PRODUCT_CARD", 0),
            "v_live": vb.get("LIVE", 0),
            "orders": int(it.get("orders") or 0),
            "buyers": int(it.get("buyers") or 0),
            "gmv": round(amount(it.get("gmv")), 2),
        })
    out.sort(key=lambda x: x["date"])
    return out


def sheet_ws():
    from sheets_utils import get_sheets_client
    return get_sheets_client().open_by_key(SHEET_ID).worksheet(SHEET_TAB)


def read_decisions(ws):
    """시트의 투입일·상태 칸 → {video_id: {...}}. 헤더가 바뀌었으면 쓰기 전에 멈춤."""
    vals = ws.get_all_values()
    if not vals or vals[0][:len(SHEET_HEADER)] != SHEET_HEADER:
        raise RuntimeError(f"「{SHEET_TAB}」 탭 헤더가 예상과 다름 — 쓰기 중단: {vals[0] if vals else '빈 탭'}")
    rows = {}
    for r in vals[1:]:
        r = (r + [""] * len(SHEET_HEADER))[:len(SHEET_HEADER)]
        if r[0].strip():
            rows[r[0].strip()] = dict(zip(SHEET_HEADER, r))
    return rows


def write_sheet(ws, existing, videos, ads_by_video, now_s):
    out = dict(existing)  # 옛 행은 그대로 유지
    for v in videos:
        f3 = v.get("first3") or {}
        ad = ads_by_video.get(v["video_id"]) or {}
        old = existing.get(v["video_id"], {})
        row = {
            "video_id": v["video_id"],
            "크리에이터": v["username"],
            "게시일시(JST)": v["post_time_jst"],
            "상품": ", ".join(p["short"] for p in v["products"]),
            "72h 조회": f3.get("views", ""),
            "72h CTR": f3.get("ctr", ""),
            "72h GMV": f3.get("gmv", ""),
            "광고비(KRW)": ad.get("cost", ""),
            "광고 매출": ad.get("revenue", ""),
            "ROI": ad.get("roi", ""),
            "갱신시각": now_s,
        }
        for k in KEEP_COLS:
            row[k] = old.get(k, "")
        out[v["video_id"]] = row
    ordered = sorted(out.values(), key=lambda r: r.get("게시일시(JST)", ""), reverse=True)
    values = [[("" if r.get(h) is None else r.get(h, "")) for h in SHEET_HEADER] for r in ordered]
    ws.update(values=values, range_name=f"A2:M{len(values) + 1}", value_input_option="RAW")
    return len(values)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-sheet", action="store_true", help="트래커 탭에 영상 행 갱신 (투입일·상태는 유지)")
    ap.add_argument("--update-app", action="store_true", help="meta-app 에서 vercel --prod")
    a = ap.parse_args()

    now = datetime.now(JST)
    now_s = now.strftime("%Y-%m-%d %H:%M")
    vj = load_json(VIDEOS_JSON)
    ads = load_json(ADS_JSON, required=False) or {}
    creators = load_json(CREATORS_JSON, required=False) or {}
    ads_by_video = ads.get("videos") or {}

    videos = []
    for v in vj.get("videos") or []:
        prods = [{"id": p.get("id"), "short": short_product(p.get("name"))} for p in v.get("products") or []]
        f3 = v.get("organic_first3d") or None
        tot = v.get("totals") or {}
        videos.append({
            "video_id": v["video_id"],
            "username": v["username"],
            "is_creator": bool(v.get("is_creator")),
            "products": prods,
            "in_campaign_product": any(p["id"] in CAMPAIGN_PRODUCTS for p in prods),
            "title": v.get("title") or "",
            "post_time_jst": v["post_time_jst"],
            "hold_until_jst": v.get("hold_until_jst"),
            "first3": None if not f3 else {"days": f3.get("days_counted"), "views": f3.get("views"),
                                           "ctr": f3.get("ctr_avg"), "gmv": f3.get("gmv")},
            "views": tot.get("views"),
            "likes": tot.get("likes"),
            "comments": tot.get("comments"),
            "gmv": tot.get("gmv_window"),
            "units": tot.get("units_sold_window"),
            "url": f"https://www.tiktok.com/@{v['username']}/video/{v['video_id']}",
            "ad": ads_by_video.get(v["video_id"]),
        })

    daily = shop_daily(now.date())

    decisions, sheet_note = {}, "시트 미사용"
    if a.write_sheet:
        ws = sheet_ws()
        existing = read_decisions(ws)
        n = write_sheet(ws, existing, videos, ads_by_video, now_s)
        decisions = {k: {kk: r.get(kk, "") for kk in KEEP_COLS} for k, r in existing.items()
                     if any(r.get(kk) for kk in KEEP_COLS)}
        sheet_note = f"「{SHEET_TAB}」 탭 {n}행 갱신 (투입일·상태 유지)"
    for v in videos:  # 시트를 못 읽을 때 화면이 쓰는 백업 사본
        v["decision"] = decisions.get(v["video_id"])

    seed = {
        "schema_version": SCHEMA_VERSION,
        "built_at_jst": now_s,
        "videos_source": {"generated_at_jst": vj.get("generated_at_jst"),
                          "latest_available_date": vj.get("latest_available_date"),
                          "hold_hours": vj.get("hold_hours")},
        "shop_source": {"start": SHOP_START, "latest_date": daily[-1]["date"]},
        "campaign_products": [{"id": k, "short": s} for k, s in CAMPAIGN_PRODUCTS.items()],
        "videos": videos,
        "shop_daily": daily,
        "ads": {k: ads.get(k) for k in ("checked_at_jst", "account_region", "currency", "account_status",
                                         "balance_krw", "campaigns", "blocker")},
        "creators": creators,
        "sheet": {"id": SHEET_ID, "gid": 1522443086, "tab": SHEET_TAB},
    }
    SEED.parent.mkdir(parents=True, exist_ok=True)
    tmp = SEED.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(seed, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, SEED)
    print(f"[TTS 대시보드] seed → {SEED.relative_to(ROOT)} · 영상 {len(videos)} · 가게 {len(daily)}일 "
          f"(~{daily[-1]['date']}) · {sheet_note}", flush=True)

    if a.update_app:
        r = subprocess.run("vercel --prod --yes", cwd=str(ROOT / "meta-app"), shell=True,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print(f"[실패] vercel 배포:\n{(r.stderr or '')[-800:]}", flush=True)
            sys.exit(1)
        print("[TTS 대시보드] vercel --prod 완료", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:          # 무음 실패 금지
        print(f"[실패] {type(ex).__name__}: {ex}", flush=True)
        sys.exit(1)
