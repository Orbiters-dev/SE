# -*- coding: utf-8 -*-
"""Meta JP 하루 ₩50,000 운영안 — 제품별 세트 2개의 「칸」 운영 자동화 (세은 2026-12-16 OK).

근거 = 「Meta JP 광고 운영안」(2026-12-14 · 대표님 승인) 「언제 무엇을 바꾸나」 표.
  칸: 스텐 머그 4(주력 1 · 예비 1 · 신규 2) / 플립탑 3(주력 1 · 예비 1 · 신규 1)
  ① 신규 7일째 몫 3% 미만 → 끔 · 3~10% → 1주 더(14일째도 10% 미만이면 끔)
     · 10% 이상 → 예비보다 크면 예비 자리로 올리고 밀린 예비는 끔(작으면 1주 더)
  ② 주력이 비싸짐(최근 7일 몫 20%↑ + 유입 1건 값이 같은 세트 나머지를 합친 값의 1.3배↑)
     → 끄기 후보 알림만 (끄는 것은 담당자 판단)
  ③ 칸이 비면 대기열(사람 2차 「집행」 + 권한 · 음악 · 제품 OK)에서 게시 3일 뒤 좋아요 많은 순으로 하루 1개
  ④ 세트가 광고 50개 한도에 닿으면, 가장 오래전에 멈춘 꺼진 광고부터 보관 (세은 2026-12-16)
     「가장 오래전에 멈춘」 = 마지막으로 돈을 쓴 날이 가장 오래된 꺼진 광고 (지출 기록이 없으면 만든 날)

정의: 몫 = 세트가 쓴 돈 중 그 영상에 쓴 돈의 비율.
      7일째 몫 = 처음 돈을 쓴 날부터 7일 / 14일째 몫 = 그다음 7일(8~14일째). (보고서 판정선 검증과 같은 계산)
표에 없는 경우(14일째 10% 이상인데 예비보다 작음 · 기존 영상이 3개 이상)는 자동으로 바꾸지 않고 알림만 보낸다.
일별 자료가 세트 합계와 안 맞거나 세트 지출이 0이면 그 판정은 보류한다(틀린 몫으로 끄지 않기 위해).

알림 = 매일 1통 (세은 2026-12-17 「아무것도 없으면 아무것도 없다고라도 메일을 보내」).
  변경(끔 · 넣음 · 보관) · 문제 · 담당자 판단이 있으면 Teams + 메일 / 아무 일 없으면 「이상 없음」 메일만.
  → 메일이 안 온 날 = 자동 실행이 안 돈 날.
예산 · 세트 상태 · 타기팅은 건드리지 않는다. on/off 판정은 Graph 실시간 값만 쓴다.

사용: python tools/meta_jp_slots.py [--dry-run] [--notify]
      --dry-run = 변경 · 알림 없이 판정과 계획만 출력
"""
import argparse
import json
import os
import re
import sys
import traceback
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "tools"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

import wl_auto_upload as W   # get · post · _request · err_of · resolve_product · ACT · GROS_IG · GRAPH_VER
import wl_d3_watchdog as w   # envget · notify · FORM_SHEET_ID · ADNAME_RE

JST = timezone(timedelta(hours=9))
LIVE = w.envget("META_JP_ACCESS_TOKEN")
SYS = w.envget("META_JP_SYSUSER_TOKEN")

SETS = {
    "stainless": {"adset": "120238769892260223", "label": "스텐 머그", "seats": 4, "budget": 33000},
    "ppsu": {"adset": "120248266438170223", "label": "플립탑", "seats": 3, "budget": 17000},
}
# 영상 제품(ASIN) → 들어갈 세트. 새 제품은 여기 추가해야 대기열에 잡힌다.
ASIN_SET = {"B0G6CCJ24K": "stainless", "B0DJNXD66N": "ppsu", "B08TZY1TFY": "ppsu", "B0B9GLVWYN": "ppsu"}

OFF_LINE = 0.03          # 신규 7일째 몫이 이보다 작으면 끔
KEEP_LINE = 0.10         # 신규가 남는 선 (14일째도 이보다 작으면 끔)
MAIN_SHARE = 0.20        # 주력 점검: 최근 7일 몫
MAIN_COST_X = 1.3        # 주력 점검: 유입 1건 값이 나머지 합친 값의 몇 배
MIN_ACTIVE = 2           # 자동으로 꺼도 세트에 남겨 두는 최소 영상 수 (주력 · 예비)
NEW_DAYS = 21            # 만든 지 이 날수 안의 광고만 신규 판정 대상 (14일 판정 + 며칠 여유)
DATA_DAYS = 28           # 일별 성과를 읽는 날수
DATA_TOL = 0.05          # 광고별 지출 합과 세트 지출의 허용 차이 (넘으면 판정 보류)
AD_LIMIT = 50            # 세트당 광고 수 한도 (보관 · 삭제 뺀 수)
ARCHIVE_MIN_IDLE = 30    # 보관 후보는 마지막 지출 뒤 이 날수 이상 지난 것만
MAX_TRY = 6              # 빈 칸 하나에 시도할 대기열 후보 수
REVIEW_STUCK_H = 48      # 심사 대기가 이 시간을 넘으면 문제로 알림
OK_STATUS = {"ACTIVE", "PENDING_REVIEW", "IN_PROCESS", "PREAPPROVED"}
ALL_STATUS = ["ACTIVE", "PAUSED", "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED", "PENDING_BILLING_INFO",
              "CAMPAIGN_PAUSED", "ARCHIVED", "ADSET_PAUSED", "IN_PROCESS", "WITH_ISSUES"]
REVIEW_SHEET_ID = os.getenv("TAG_SHEET_ID") or "13S1cST2ukuNNHNUmyXAr1HuaYPsuuK_EfUQ10IWIQsE"
REVIEW_TAB = "JP Content Review"
NOTIFIED_MARK = os.path.join(BASE, ".tmp", "meta_jp_slots_notified")   # 이 실행이 직접 알림을 보냈다는 표시


# ───────────────────────── 공통 ─────────────────────────
def get_all(path, tok, **p):
    """Graph edge 전 페이지. 오류는 예외로 올린다(반쪽 자료로 판정 금지)."""
    res = W.get(path, tok, **p)
    out = []
    while True:
        if not isinstance(res, dict) or "err" in res:
            raise RuntimeError(f"Graph 오류 {path}: {W.err_of(res or {}).get('message', '')[:160]}")
        out += res.get("data") or []
        nxt = (res.get("paging") or {}).get("next")
        if not nxt:
            return out
        res = W._request(nxt)


def jst_date(ts):
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z").astimezone(JST).date()


def short(ad):
    m = w.ADNAME_RE.search(ad.get("name") or "")
    return m.group(1) if m else (ad.get("name") or "")[:32]


def pct(x):
    return f"{x * 100:.1f}%"


def won(x):
    return f"₩{x:,.0f}"


def ok(resp):
    return bool(isinstance(resp, dict) and (resp.get("success") or resp.get("id")))


def _lpv(row):
    return next((float(a.get("value") or 0) for a in row.get("actions") or []
                 if a.get("action_type") == "landing_page_view"), 0.0)


def _status_filter():
    return json.dumps([{"field": "ad.effective_status", "operator": "IN", "value": ALL_STATUS}])


# ───────────────────────── 읽기 ─────────────────────────
def load_state(key, yday):
    """세트 하나의 실시간 상태 + 최근 DATA_DAYS일 일별 지출 · 유입."""
    cfg = SETS[key]
    sid = cfg["adset"]
    info = W.get(sid, LIVE, fields="name,status,effective_status,daily_budget,learning_stage_info")
    if not isinstance(info, dict) or "err" in info or "id" not in info:
        raise RuntimeError(f"세트 조회 오류 {sid}: {W.err_of(info or {}).get('message', '')[:160]}")
    ads = get_all(f"{sid}/ads", LIVE, limit=200,
                  fields="name,status,effective_status,created_time,issues_info,creative{id}")
    tr = json.dumps({"since": (yday - timedelta(days=DATA_DAYS - 1)).isoformat(), "until": yday.isoformat()})
    rows = get_all(f"{sid}/insights", LIVE, level="ad", fields="ad_id,spend,actions", time_increment=1,
                   time_range=tr, filtering=_status_filter(), limit=500)
    tot = get_all(f"{sid}/insights", LIVE, fields="spend,actions", time_increment=1, time_range=tr, limit=100)
    spend, lpv, ad_sum = defaultdict(dict), defaultdict(dict), defaultdict(float)
    for r in rows:
        ad_id, day = r.get("ad_id"), r.get("date_start")
        if not ad_id or not day:
            raise RuntimeError(f"{cfg['label']} 일별 자료에 광고 id · 날짜가 없는 줄이 있음")
        spend[ad_id][day] = float(r.get("spend") or 0)
        lpv[ad_id][day] = _lpv(r)
        ad_sum[day] += spend[ad_id][day]
    return {"key": key, "cfg": cfg, "info": info, "ads": ads, "yday": yday,
            "spend": dict(spend), "lpv": dict(lpv), "ad_sum": dict(ad_sum),
            "set_spend": {r["date_start"]: float(r.get("spend") or 0) for r in tot if r.get("date_start")},
            "set_lpv": {r["date_start"]: _lpv(r) for r in tot if r.get("date_start")}}


def _days(d0, d1):
    return [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def sums(st, ad_id, d0, d1):
    """(광고 지출, 광고 유입, 세트 지출, 세트 유입) — d0~d1."""
    ds = _days(d0, d1)
    return (sum(st["spend"].get(ad_id, {}).get(d, 0) for d in ds), sum(st["lpv"].get(ad_id, {}).get(d, 0) for d in ds),
            sum(st["set_spend"].get(d, 0) for d in ds), sum(st["set_lpv"].get(d, 0) for d in ds))


def share(st, ad_id, d0, d1):
    a, _, s, _ = sums(st, ad_id, d0, d1)
    return a / s if s > 0 else 0.0


def window_ok(st, d0, d1):
    """그 기간 자료를 믿을 수 있나 — 세트 지출이 있고, 광고별 지출 합이 세트 지출과 맞아야 한다."""
    ds = _days(d0, d1)
    s = sum(st["set_spend"].get(d, 0) for d in ds)
    a = sum(st["ad_sum"].get(d, 0) for d in ds)
    return s > 0 and abs(a - s) <= DATA_TOL * s


# ───────────────────────── 판정 (읽은 값만으로 계산 — 변경 없음) ─────────────────────────
def judge(st):
    """반환: roles{ad_id: (칸, 설명)} · offs[(ad, 이유)] · notices[담당자가 볼 판정 결과]
            · holds[자료 문제로 보류한 판정] · active[켜진 광고]."""
    yday = st["yday"]
    act = [a for a in st["ads"] if a.get("status") == "ACTIVE"]
    for a in act:
        a["created"] = jst_date(a["created_time"])
        a["is_new"] = (yday - a["created"]).days < NEW_DAYS
        first = min((d for d, v in st["spend"].get(a["id"], {}).items() if v > 0), default=None)
        a["d0"] = date.fromisoformat(first) if (a["is_new"] and first) else a["created"]
        a["age"] = max((yday - a["d0"]).days + 1, 0)              # 끝난 날 기준 며칠째 (오늘 넣은 광고 = 0)
        a["recent"] = share(st, a["id"], yday - timedelta(days=6), yday)
        a["w7"] = (a["d0"], a["d0"] + timedelta(days=6))
        a["w14"] = (a["d0"] + timedelta(days=7), a["d0"] + timedelta(days=13))
        a["s7"] = share(st, a["id"], *a["w7"]) if a["is_new"] and a["age"] >= 7 else None
        a["s14"] = share(st, a["id"], *a["w14"]) if a["is_new"] and a["age"] >= 14 else None
        a["k7"] = None
    est = [a for a in act if not a["is_new"]]
    news = sorted((a for a in act if a["is_new"]), key=lambda a: (a["d0"], a["created_time"]))
    roles, offs, notices, holds, off_ids = {}, [], [], [], set()

    def pool_for(n, win):
        """그 신규와 견줄 「기존」 영상 = 예전부터 켜진 영상 + 먼저 들어와 이미 예비로 올라간 신규. 몫 큰 순."""
        p = [x for x in est if x["id"] not in off_ids]
        p += [m for m in news if m is not n and m["d0"] < n["d0"] and m["k7"] == "promoted" and m["id"] not in off_ids]
        return sorted(p, key=lambda x: -share(st, x["id"], *win))

    def versus_backup(n, win, val, label, first_day):
        """10% 이상인 신규를 예비와 비교. 반환 promoted / smaller / crowded.
        기존 영상이 정확히 2개(주력 · 예비)일 때만 예비를 자동으로 끈다 — 3개 이상이면 알림만."""
        p = pool_for(n, win)
        if len(p) < 2:
            roles[n["id"]] = ("예비", f"{label} 몫 {pct(val)} (10% 이상) → 예비 자리")
            return "promoted"
        bk = p[1]
        bks = share(st, bk["id"], *win)
        if val <= bks:
            return "smaller"
        if len(p) > 2:
            roles[n["id"]] = ("신규", f"{label} 몫 {pct(val)} · 예비({short(bk)} {pct(bks)})보다 큼")
            if first_day:
                notices.append(f"{short(n)}: {label} 몫 {pct(val)}로 예비보다 크지만 기존 영상이 {len(p)}개라 "
                               f"자동으로 바꾸지 않음 — 어느 영상을 끌지 정해 주세요")
            return "crowded"
        off_ids.add(bk["id"])
        offs.append((bk, f"밀린 예비 — 신규 {short(n)}의 {label} 몫 {pct(val)} > 예비 {pct(bks)}"))
        roles[bk["id"]] = ("밀림", f"같은 기간 몫 {pct(bks)} → 끔")
        roles[n["id"]] = ("예비", f"{label} 몫 {pct(val)} → 예비 자리로 올림 (밀린 예비 {short(bk)} 끔)")
        return "promoted"

    for n in news:
        age, s7 = n["age"], n["s7"]
        if age < 7:
            roles[n["id"]] = ("신규", f"{max(age, 0)}일째 · 판정 전")
            continue
        if not window_ok(st, *n["w7"]) or (age >= 14 and not window_ok(st, *n["w14"])):
            roles[n["id"]] = ("신규", f"{age}일째 · 판정 보류(자료 확인 필요)")
            holds.append(f"{short(n)}: 판정 기간의 세트 지출이 0이거나 광고별 합과 안 맞아 판정을 보류함")
            continue
        # 7일 판정 — 다시 계산해도 같은 값이 나오므로 실행을 하루 놓쳐도 다음 날 따라잡는다
        if s7 < OFF_LINE:
            n["k7"] = "off"
        elif s7 < KEEP_LINE:
            n["k7"] = "band"
        elif age < 14:
            n["k7"] = versus_backup(n, n["w7"], s7, "7일째", age == 7)
        else:
            p = pool_for(n, n["w7"])
            n["k7"] = "promoted" if (len(p) < 2 or s7 > share(st, p[1]["id"], *n["w7"])) else "smaller"
        if age < 14:
            if n["k7"] == "off":
                off_ids.add(n["id"])
                offs.append((n, f"신규 7일째 몫 {pct(s7)} (3% 미만)"))
                roles[n["id"]] = ("신규", f"7일째 몫 {pct(s7)} → 끔")
            elif n["k7"] == "band":
                roles[n["id"]] = ("신규", f"7일째 몫 {pct(s7)} (3~10%) → 1주 더 ({age}일째)")
                if age == 7:
                    notices.append(f"{short(n)}: 7일째 몫 {pct(s7)} (3~10%) → 1주 더 지켜봄")
            elif n["k7"] == "smaller":
                roles[n["id"]] = ("신규", f"7일째 몫 {pct(s7)} · 예비보다 작음 → 1주 더 ({age}일째)")
                if age == 7:
                    notices.append(f"{short(n)}: 7일째 몫 {pct(s7)} (10% 이상, 예비보다 작음) → 1주 더 지켜봄")
            continue
        if n["k7"] == "promoted" or age > 20:
            continue                                  # 예비로 올라갔거나 판정 창이 지난 영상 — 아래에서 기존으로 순위 매김
        s14 = n["s14"]
        if s14 < KEEP_LINE:
            off_ids.add(n["id"])
            offs.append((n, f"신규 14일째 몫 {pct(s14)} (10% 미만)"))
            roles[n["id"]] = ("신규", f"14일째 몫 {pct(s14)} → 끔")
            continue
        if versus_backup(n, n["w14"], s14, "14일째", age == 14) == "smaller":
            roles[n["id"]] = ("신규", f"14일째 몫 {pct(s14)} · 예비보다 작음 ({age}일째)")
            if age == 14:
                notices.append(f"{short(n)}: 14일째 몫 {pct(s14)} (10% 이상)이지만 예비보다 작음 — "
                               f"표에 없는 경우라 그대로 둠. 계속 둘지 정해 주세요")

    # 기존(예전부터 켜진 영상 + 예비로 올라간 신규 + 판정 창이 지난 영상)을 최근 7일 몫 순으로 주력 · 예비
    ranked = sorted((a for a in act if a["id"] not in off_ids and (a["id"] not in roles or roles[a["id"]][0] == "예비")),
                    key=lambda a: -a["recent"])
    for i, a in enumerate(ranked):
        note = roles.get(a["id"], (None, ""))[1]
        roles[a["id"]] = ("주력" if i == 0 else ("예비" if i == 1 else "기존(자리 밖)"), note)
    return {"roles": roles, "offs": offs, "notices": notices, "holds": holds, "active": act}


def main_check(st, live, as_of):
    """주력이 비싸졌나. 반환 (광고, 몫, 주력 1건 값 또는 None, 나머지 1건 값) 또는 None."""
    win = (as_of - timedelta(days=6), as_of)
    if len(live) < 2 or not window_ok(st, *win):
        return None
    top = max(live, key=lambda a: sums(st, a["id"], *win)[0])
    sp, lv, ssp, slv = sums(st, top["id"], *win)
    if ssp <= 0 or sp / ssp < MAIN_SHARE:
        return None
    rest_sp, rest_lv = ssp - sp, slv - lv
    if rest_sp <= 0 or rest_lv <= 0:
        return None
    rest_cost = rest_sp / rest_lv
    if lv <= 0:
        return (top, sp / ssp, None, rest_cost)       # 돈은 썼는데 유입 0건
    cost = sp / lv
    return (top, sp / ssp, cost, rest_cost) if cost >= MAIN_COST_X * rest_cost else None


# ───────────────────────── 대기열 ─────────────────────────
def _gspread():
    from google.oauth2.service_account import Credentials
    import gspread
    creds = Credentials.from_service_account_file(
        os.path.join(BASE, "credentials", "google_service_account.json"),
        scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    return gspread.authorize(creds)


def load_review(gc):
    """심사 시트 → 사람 2차 「집행」 줄만."""
    rows = gc.open_by_key(REVIEW_SHEET_ID).worksheet(REVIEW_TAB).get_all_values()
    hdr = rows[0] if rows else []
    need = ("shortcode", "ct_id", "handle", "post_date", "d3_likes", "verdict", "reviewed_at")
    if any(n not in hdr for n in need):
        raise RuntimeError(f"심사 시트 머리글이 바뀜 — 필요한 열 {need}")
    out = []
    for r in rows[1:]:
        d = dict(zip(hdr, r + [""] * (len(hdr) - len(r))))
        if d["shortcode"].strip() and d["reviewed_at"].strip() and d["verdict"].strip() == "집행":
            out.append({k: d[k].strip() for k in need})
    return out


def load_form(gc):
    """투고완료 폼 → {게시물 코드: {product, paid, adcode}}. 제품은 「お受け取りいただいた商品」 칸 중 값이 있는 것."""
    ws = next((x for x in gc.open_by_key(w.FORM_SHEET_ID).worksheets() if x.title == "투고완료"), None)
    if ws is None:
        raise RuntimeError("폼 「투고완료」 탭 없음")
    rows = ws.get_all_values()
    hdr = rows[0] if rows else []
    i_prod = [i for i, h in enumerate(hdr) if h.strip() == "お受け取りいただいた商品"]
    i_url = next((i for i, h in enumerate(hdr) if "投稿URL" in h and "Instagram" in h), -1)
    i_code = next((i for i, h in enumerate(hdr) if "広告コード" in h), -1)
    i_deal = next((i for i, h in enumerate(hdr) if "契約形態" in h), -1)
    if not i_prod or min(i_url, i_code, i_deal) < 0:
        raise RuntimeError("폼 「투고완료」 탭 머리글이 바뀜 (商品 · 投稿URL · 広告コード · ご契約形態)")
    out = {}
    for r in rows[1:]:
        r = r + [""] * (len(hdr) - len(r))
        m = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_\-]+)", r[i_url])
        if not m:
            continue
        codes = re.findall(r"adcode-[A-Za-z0-9_\-]+", r[i_code])
        out.setdefault(m.group(1), {"product": " ".join(r[i] for i in i_prod if r[i].strip()),
                                    "paid": "有償" in r[i_deal], "adcode": codes[0] if codes else None})
    return out


def covered(r, all_ads):
    """그 영상으로 만든 광고가 계정에 있었나(보관된 광고 포함). CT 번호 · 게시물 코드 → 핸들 + 게시일 뒤 생성."""
    ct, sc = r["ct_id"], r["shortcode"]
    for a in all_ads:
        nm = a.get("name") or ""
        if (ct and re.search(rf"CT-{re.escape(ct)}(?!\d)", nm)) or (sc and sc in nm):
            return True
    h = re.sub(r"[^A-Za-z0-9]", "_", r["handle"] or "").upper().strip("_")
    if h:
        for a in all_ads:
            if f"_{h}_" in (a.get("name") or "").upper() and (a.get("created_time") or "")[:10] >= r["post_date"][:10]:
                return True
    return False


def build_queue(today):
    """광고가 한 번도 없던 사람 2차 「집행」 영상 → 세트별, 게시 3일 뒤 좋아요 많은 순. (권한 · 음악은 넣을 때 확인)
    반환 (세트별 후보 목록, 건너뛴 영상 설명)."""
    gc = _gspread()
    review, form = load_review(gc), load_form(gc)
    all_ads = get_all(f"{W.ACT}/ads", LIVE, limit=500, effective_status=json.dumps(ALL_STATUS), fields="name,created_time")
    d3 = (today - timedelta(days=3)).isoformat()
    q, held = {k: [] for k in SETS}, []
    for r in review:
        if covered(r, all_ads):
            continue
        tag = f"@{r['handle']} ({r['shortcode']})"
        if not r["post_date"] or r["post_date"][:10] > d3 or not r["d3_likes"]:
            held.append(f"{tag} — 게시 3일 뒤 좋아요가 아직 없음")
            continue
        try:
            likes = float(r["d3_likes"])
        except ValueError:
            held.append(f"{tag} — 좋아요 값이 숫자가 아님")
            continue
        f = form.get(r["shortcode"])
        prod = W.resolve_product(f["product"]) if f else None      # (ASIN, 도착 페이지, 제품 표기) 또는 None
        key = ASIN_SET.get(prod[0]) if prod else None
        if not key:
            held.append(f"{tag} — 제품 확인 안 됨 (투고완료 폼{'의 제품 표기 판별 불가' if f else '에 없음'})")
            continue
        q[key].append({**r, "likes": likes, "product": prod, "paid": f["paid"], "adcode": f["adcode"]})
    for k in q:
        q[k].sort(key=lambda c: -c["likes"])
    return q, held


# ───────────────────────── 바꾸기 ─────────────────────────
def pick_oldest_paused(sid, ads, today):
    """가장 오래전에 멈춘 꺼진 광고를 고른다. 반환 (광고, 마지막 지출일 또는 만든 날, None) 또는 (None, None, 이유)."""
    paused = [a for a in ads if a.get("status") == "PAUSED"]
    if not paused:
        return None, None, "꺼진 광고가 없음"
    rows = get_all(f"{sid}/insights", LIVE, level="ad", fields="ad_id,spend", date_preset="maximum",
                   time_increment="monthly", filtering=_status_filter(), limit=500)
    last_month = {}                                   # ad_id → 마지막으로 돈 쓴 달의 (시작일, 끝일)
    for r in rows:
        ad_id, m0, m1 = r.get("ad_id"), r.get("date_start"), r.get("date_stop")
        if not (ad_id and m0 and m1):
            raise RuntimeError("월별 지출 자료에 광고 id · 날짜가 없는 줄이 있음 — 보관 후보를 고르지 않음")
        if float(r.get("spend") or 0) > 0 and m0 > last_month.get(ad_id, ("", ""))[0]:
            last_month[ad_id] = (m0, m1)

    def month_of(a):
        return last_month[a["id"]][0][:7] if a["id"] in last_month else jst_date(a["created_time"]).isoformat()[:7]

    def last_day(a):
        """마지막으로 돈 쓴 날(YYYY-MM-DD). 지출 기록이 없으면 만든 날."""
        if a["id"] not in last_month:
            return jst_date(a["created_time"]).isoformat()
        m0, m1 = last_month[a["id"]]
        daily = get_all(f"{a['id']}/insights", LIVE, fields="spend", time_increment=1,
                        time_range=json.dumps({"since": m0, "until": m1}), limit=100)
        return max((r["date_start"] for r in daily if float(r.get("spend") or 0) > 0), default=m0)

    first_month = min(month_of(a) for a in paused)
    cands = [(last_day(a), a["created_time"], a) for a in paused if month_of(a) == first_month]   # 같은 달 안에서 날짜로 가림
    if not cands:
        return None, None, "보관 후보를 못 찾음"
    day, _, ad = min(cands, key=lambda c: (c[0], c[1]))
    if (today - date.fromisoformat(day)).days < ARCHIVE_MIN_IDLE:
        return None, None, f"가장 오래된 꺼진 광고도 {day}까지 돈을 씀({ARCHIVE_MIN_IDLE}일 안) — 자동 보관 안 함"
    return ad, day, None


def ad_name(c, today):
    htok = re.sub(r"[^A-Za-z0-9]", "_", c["handle"] or "").upper().strip("_")
    return (f"Y{today.strftime('%y')}M{today.strftime('%m')}D{today.strftime('%d')}_Grosmimi_RKT_"
            f"WL-{'P' if c['paid'] else 'G'}_{htok}_{c['product'][0]}_CT-{c['ct_id'] or c['shortcode']}")


def _delete_creative(cid):
    """광고에 못 붙인 소재 정리 (남아도 지출은 없지만 흔적을 줄인다). 실패해도 진행."""
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"https://graph.facebook.com/{W.GRAPH_VER}/{cid}?access_token={urllib.parse.quote(LIVE)}",
            method="DELETE"), timeout=30)
        return True
    except Exception as ex:
        print(f"WARN: 소재 {cid} 정리 실패(수동 정리 대상): {str(ex)[:80]}")
        return False


def add_to_set(c, st, today, dry):
    """대기열 영상 1개를 세트에 넣는다. 반환 (added / would_add / skip / fail, 설명).
    skip = 그 영상은 못 넣음(권한 · 음악 등) → 다음 후보로. fail = 오류 → 알림."""
    sid, handle, sc = st["cfg"]["adset"], c["handle"], c["shortcode"]
    asin, lp, utmp = c["product"]
    tag = f"@{handle} (좋아요 {c['likes']:.0f})"
    name = ad_name(c, today)
    if any((a.get("name") or "") == name for a in st["ads"]):
        return "skip", f"{tag} — 같은 이름의 광고가 이미 세트에 있음"
    res = W.get(f"{W.GROS_IG}/branded_content_advertisable_medias", SYS, permalinks=json.dumps([sc]))
    if "err" in res:
        return "fail", f"{tag} — 광고 권한 조회 오류: {W.err_of(res).get('message', '')[:80]}"
    if not (res.get("data") or []):
        return "skip", f"{tag} — 광고 권한 없음"
    media = res["data"][0]["id"]
    bd = W.get(W.GROS_IG, SYS, fields=f"business_discovery.username({handle}){{id}}")
    if "err" in bd:
        return "fail", f"{tag} — 크리에이터 계정 조회 오류: {W.err_of(bd).get('message', '')[:80]}"
    cig = (bd.get("business_discovery") or {}).get("id")
    if not cig:
        return "skip", f"{tag} — 크리에이터 계정 조회 불가(비공개 또는 일반 계정)"
    victim, victim_day, arch = None, None, ""
    if len(st["ads"]) >= AD_LIMIT:                    # 세트 한도 → 가장 오래전에 멈춘 꺼진 광고를 보관해야 들어감
        victim, victim_day, why = pick_oldest_paused(sid, st["ads"], today)
        if victim is None:
            return "fail", f"{tag} — 세트가 광고 {AD_LIMIT}개 한도인데 보관할 광고를 못 고름: {why}"
        arch = f" · 먼저 보관: {victim['name'][:50]} (마지막 지출 {victim_day})"
    if dry:
        return "would_add", f"{tag} → {name}{arch} (음악 검사는 실제로 넣을 때)"
    fbv = W.post(f"{W.ACT}/advideos", SYS, {"source_instagram_media_id": media})
    if "id" not in fbv:
        return "fail", f"{tag} — 영상 복사 실패: {W.err_of(fbv).get('message', '')[:80]}"
    htok = re.sub(r"[^a-z0-9]", "", (handle or "").lower()) or "unknown"
    payload = {"name": name, "source_instagram_media_id": media, "instagram_user_id": cig,
               "instagram_branded_content": json.dumps({"sponsor_id": W.GROS_IG}),
               "call_to_action": json.dumps({"type": "LEARN_MORE", "value": {"link": lp}}),
               "url_tags": f"utm_source=traffic&utm_medium=meta&utm_campaign=UGC_Grosmimi&utm_content={utmp}_{htok}",
               "contextual_multi_ads": json.dumps({"enroll_status": "OPT_IN"})}
    if c["adcode"]:
        payload["branded_content"] = json.dumps({"instagram_boost_post_access_token": c["adcode"], "ad_format": 3})
    cr = W.post(f"{W.ACT}/adcreatives", LIVE, payload)
    if "id" not in cr:
        e = W.err_of(cr)
        if e.get("error_subcode") == 2875030:
            return "skip", f"{tag} — 저작권 음악이라 광고 불가"
        return "fail", f"{tag} — 광고 소재 만들기 실패: {(e.get('error_user_msg') or e.get('message') or '')[:100]}"
    if victim is not None:                            # 소재까지 만들어진 뒤에만 보관한다 (보관은 되돌릴 수 없음)
        az = W.post(victim["id"], LIVE, {"status": "ARCHIVED"})
        if not ok(az):
            _delete_creative(cr["id"])
            return "fail", f"{tag} — 보관 실패({victim['name'][:40]}): {W.err_of(az).get('message', '')[:80]}"
        st["ads"] = [a for a in st["ads"] if a["id"] != victim["id"]]
    ad = W.post(f"{W.ACT}/ads", LIVE, {"name": name, "adset_id": sid,
                                       "creative": json.dumps({"creative_id": cr["id"]}), "status": "ACTIVE"})
    if "id" not in ad:
        _delete_creative(cr["id"])
        return "fail", (f"{tag} — 광고 만들기 실패{' (보관은 이미 됨 —' + arch[3:] + ')' if victim is not None else ''}: "
                        f"{W.err_of(ad).get('message', '')[:100]}")
    st["ads"].append({"id": ad["id"], "name": name, "status": "ACTIVE"})
    return "added", f"{tag} → {name} (광고 {ad['id']}){arch}"


# ───────────────────────── 실행 ─────────────────────────
def run_set(key, yday, today, now, dry, out, queue_box):
    """세트 하나: 상태 점검 → 판정대로 끔 → 빈 칸 채움. 결과는 out 에 쌓는다."""
    cfg = SETS[key]
    label = cfg["label"]
    st = load_state(key, yday)
    info = st["info"]
    if info.get("effective_status") != "ACTIVE":
        out["problems"].append(f"{label} 세트가 꺼져 있음 ({info.get('effective_status')}) — 판정 · 넣기 건너뜀")
        out["body"].append(f"■ {label} — 세트 꺼짐")
        return
    budget = int(info.get("daily_budget") or 0)
    if budget != cfg["budget"]:
        out["problems"].append(f"{label} 하루 예산이 {won(budget)} (운영안 {won(cfg['budget'])})")
    ysp = st["set_spend"].get(yday.isoformat(), 0)
    if ysp <= 0:
        out["problems"].append(f"{label} 어제({yday}) 지출 ₩0 — 게재가 멈춘 상태")
    res = judge(st)
    act = res["active"]
    out["problems"] += [f"{label} · {h}" for h in res["holds"]]
    for a in act:                                     # 켜 둔 광고의 게재 상태
        es = a.get("effective_status")
        if es not in OK_STATUS:
            iss = next((f"{i.get('error_code')} {(i.get('error_summary') or i.get('error_message') or '')[:80]}"
                        for i in a.get("issues_info") or []), "")
            out["problems"].append(f"{label} · {short(a)}: 켜 두었지만 게재 안 됨 ({es}) {iss}".rstrip())
        elif es in ("PENDING_REVIEW", "IN_PROCESS") and \
                now - datetime.strptime(a["created_time"], "%Y-%m-%dT%H:%M:%S%z") > timedelta(hours=REVIEW_STUCK_H):
            out["problems"].append(f"{label} · {short(a)}: 심사 대기 {REVIEW_STUCK_H}시간 넘음 ({es})")
    off_done = set()                                  # 이번 실행에서 끈(dry-run 이면 끌 예정인) 광고
    for ad, why in res["offs"]:
        if len(act) - len(off_done) <= MIN_ACTIVE:
            out["problems"].append(f"{label} · {short(ad)}: 판정은 「끔」({why})인데 끄면 켜진 영상이 "
                                   f"{MIN_ACTIVE}개 미만 — 그대로 둠")
            continue
        if dry:
            out["changes"].append(f"{label} · 끌 예정: {short(ad)} — {why}")
            off_done.add(ad["id"])
            continue
        pz = W.post(ad["id"], LIVE, {"status": "PAUSED"})
        if ok(pz):
            out["changes"].append(f"{label} · 끔: {short(ad)} — {why}")
            off_done.add(ad["id"])
        else:
            out["problems"].append(f"{label} · {short(ad)} 끄기 실패: {W.err_of(pz).get('message', '')[:100]}")
    out["asks"] += [f"{label} · {n}" for n in res["notices"]]
    live = [a for a in act if a["id"] not in off_done]
    mc = main_check(st, live, yday)                   # 주력 점검 — 새로 걸린 날과 매주 월요일에만 알림
    if mc and (not main_check(st, live, yday - timedelta(days=1)) or today.weekday() == 0):
        top, sh, cost, rest = mc
        out["asks"].append(f"{label} · 주력 끄기 후보: {short(top)} — 최근 7일 몫 {pct(sh)} · 유입 1건 "
                           f"{won(cost) if cost else '0건(값 없음)'} vs 나머지 {won(rest)} (끌지는 담당자 판단)")
    free = cfg["seats"] - len(live)                   # 빈 칸 채우기 — 하루 1개
    fill_line = ""
    if free < 0:
        out["problems"].append(f"{label} 켜진 영상 {len(live)}개 — 칸 수({cfg['seats']}) 초과")
    elif free > 0:
        try:
            if "q" not in queue_box:
                queue_box["q"], held = build_queue(today)
                out["held"] += held
            cands = queue_box["q"][key]
            added = False
            for c in cands[:MAX_TRY]:
                stt, detail = add_to_set(c, st, today, dry)
                print(f"  [{key}] {stt}: {detail}")
                if stt in ("added", "would_add"):
                    word = "넣음" if stt == "added" else "넣을 예정"
                    out["changes"].append(f"{label} · {word}: {detail}")
                    fill_line = f"빈 칸 {free} → 1개 {word}"
                    added = True
                    break
                (out["problems"] if stt == "fail" else out["held"]).append(f"{label} · {detail}")
            if not cands:
                fill_line = f"빈 칸 {free} · 대기열 없음"
                if res["offs"] or today.weekday() == 0:   # 칸이 빈 날과 매주 월요일에만 알림
                    out["asks"].append(f"{label} · 빈 칸 {free}개인데 대기열에 넣을 영상이 없음")
            elif not added:
                out["problems"].append(f"{label} 빈 칸 {free}개 — 대기열 앞 {min(len(cands), MAX_TRY)}개를 모두 못 넣음")
                fill_line = f"빈 칸 {free} · 못 채움"
        except Exception as e:                        # 앞에서 끈 내역은 그대로 보고돼야 하므로 여기서 잡는다
            out["errors"].append(f"{label} 빈 칸 채우기 중 오류: {str(e)[:160]}")
            fill_line = f"빈 칸 {free} · 채우기 오류"
    ls = (info.get("learning_stage_info") or {}).get("status")
    out["body"].append(f"■ {label} — 하루 {won(budget)} · 칸 {cfg['seats']} · 켜짐 {len(live)} · 어제 지출 {won(ysp)}"
                       + (f" · 학습 {ls}" if ls else "") + (f" · {fill_line}" if fill_line else ""))
    w7 = (yday - timedelta(days=6), yday)
    order = {"주력": 0, "예비": 1, "기존(자리 밖)": 2, "신규": 3}
    for a in sorted(act, key=lambda a: (order.get(res["roles"].get(a["id"], ("", ""))[0], 9), -a["recent"])):
        role, note = res["roles"].get(a["id"], ("", ""))
        sp, lv, _, _ = sums(st, a["id"], *w7)
        mark = (" [끌 예정]" if dry else " [끔]") if a["id"] in off_done else ""
        out["body"].append(f"  {role:4} {short(a)[:28]:28} 최근 7일 몫 {pct(a['recent']):>6} · 유입 1건 "
                           f"{won(sp / lv) if lv else '-':>5}" + (f" · {note}" if note else "") + mark)


def run(dry):
    now = datetime.now(JST)
    today, yday = now.date(), now.date() - timedelta(days=1)
    out = {"today": today, "problems": [], "changes": [], "asks": [], "held": [], "body": [], "errors": []}
    try:
        on_sets = get_all(f"{W.ACT}/adsets", LIVE, fields="name,daily_budget",
                          effective_status=json.dumps(["ACTIVE"]), limit=200)
        expected = {cfg["adset"] for cfg in SETS.values()}
        for s in on_sets:
            if s.get("id") not in expected:
                out["problems"].append(f"운영안 밖의 광고세트가 켜져 있음: {(s.get('name') or '')[:50]} "
                                       f"(하루 {won(float(s.get('daily_budget') or 0))})")
    except Exception as e:
        out["errors"].append(f"켜진 광고세트 목록 조회 오류: {str(e)[:160]}")
    queue_box = {}
    for key in SETS:
        try:                                          # 한 세트의 오류가 다른 세트 결과 보고를 막지 않게
            run_set(key, yday, today, now, dry, out, queue_box)
        except Exception as e:
            out["errors"].append(f"{SETS[key]['label']} 처리 중 오류: {str(e)[:160]}")
            print(traceback.format_exc())
    return out


def mail_only(text, subject):
    """아무 일 없는 날 알림 = 메일만 (Teams 는 뭔가 있는 날만 울리게).
    w.notify 를 그대로 쓰되 Teams 웹훅 값만 비워 메일 쪽만 타게 한다. 반환 = 성공한 채널 목록."""
    orig = w.envget
    w.envget = lambda key: None if key == "TEAMS_WEBHOOK_URL_SEEUN" else orig(key)
    try:
        return w.notify(text, subject=subject)
    finally:
        w.envget = orig


def main():
    ap = argparse.ArgumentParser(description="Meta JP 하루 5만 원 운영안 — 칸 운영")
    ap.add_argument("--dry-run", action="store_true", help="변경 · 알림 없이 판정과 계획만 출력")
    ap.add_argument("--notify", action="store_true",
                    help="세은에게 알림 (매일 1통 — 아무 일 없으면 「이상 없음」 메일만)")
    args = ap.parse_args()
    if os.path.exists(NOTIFIED_MARK):
        os.remove(NOTIFIED_MARK)
    if not LIVE or not SYS:
        print("FATAL: META_JP_ACCESS_TOKEN / META_JP_SYSUSER_TOKEN 미설정")
        sys.exit(1)
    r = run(args.dry_run)
    problems = r["errors"] + r["problems"]
    quiet = not (r["changes"] or problems or r["asks"])     # 아무 일 없는 날
    head = (f"[Meta JP 5만 원 운영] {r['today']}{' (DRY-RUN)' if args.dry_run else ''} — "
            f"{'이상 없음 · ' if quiet else ''}"
            f"변경 {len(r['changes'])} · 문제 {len(problems)} · 판단할 일 {len(r['asks'])}")
    lines = [head]
    if quiet:
        lines.append("오늘 바뀐 것 · 문제 · 판단할 일이 없습니다.")
    for title, items in (("문제", problems), ("판단할 일", r["asks"]), ("바뀐 것", r["changes"])):
        if items:
            lines.append(f"▼ {title}")
            lines += [f"  - {x}" for x in items]
    lines.append("▼ 지금 상태")
    lines += r["body"]
    if r["held"]:
        lines.append("▼ 대기열에서 건너뛴 영상")
        lines += [f"  - {x}" for x in r["held"][:20]]
    report = "\n".join(lines)
    print(report)
    if quiet:
        print("\n변경 · 문제 · 판단할 일 없음 — 알림을 켠 실행(--notify)이면 「이상 없음」 메일만 보냄 (Teams 없음)")
    if args.notify and not args.dry_run:
        try:
            # 아무 일 없는 날도 메일 1통 (세은 2026-12-17). Teams 는 뭔가 있는 날만.
            sent = mail_only(report, head) if quiet else w.notify(report, subject=head)
        except Exception as e:
            sent = []
            print(f"WARN: 알림 발송 예외 — {str(e)[:120]}")
        print("\n알림:", ",".join(sent) if sent else "전 채널 실패")
        if sent:
            os.makedirs(os.path.dirname(NOTIFIED_MARK), exist_ok=True)
            open(NOTIFIED_MARK, "w", encoding="utf-8").write(",".join(sent))
        else:
            sys.exit(1)
    if r["errors"]:
        sys.exit(1)                                   # 실행 오류 = 비정상 종료 (다음 예약 시각에 다시 시도)


if __name__ == "__main__":
    main()
