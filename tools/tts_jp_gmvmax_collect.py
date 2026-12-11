# -*- coding: utf-8 -*-
"""TTS JP 크리에이터 영상 수집기 (GMV Max 72h 투입용) — 2026-12-09

하는 일 (읽기 전용, 광고·샵 설정 변경 없음):
  1) TikTok Shop JP Partner API로 우리 상품이 달린 영상 목록을 모은다 (shop_videos/performance)
  2) 영상별 일별 오가닉 성과(조회·CTR·GMV·구매자)를 모은다 (shop_videos/{id}/performance, 1D)
  3) 게시 시각(JST)과 경과 시간, 72h 경과 여부, 게시일 포함 첫 3일 오가닉 합계를 계산한다
  4) data/tts_jp_videos.json 에 쓴다 (실행기·대시보드가 읽음)

주의:
  - Partner API 성과는 1~2일 늦게 반영된다 (latest_available_date 기록).
  - 게시 시각은 API video_post_time(JST)을 쓰고, 없으면 영상 ID 상위 32비트(업로드 UTC초)로 계산한다.
  - access token 만료(105002) 시 refresh 후 .env 의 TIKTOK_SHOP_JP_ACCESS/REFRESH_TOKEN 을 갱신한다.

사용: python tools/tts_jp_gmvmax_collect.py [--days 60] [--hold-hours 72] [--official grosmimi_jp] [--out data/tts_jp_videos.json]
"""
import argparse, hashlib, hmac, json, os, shutil, socket, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, ".env")
API = "https://open-api.tiktokglobalshop.com"
JST = timezone(timedelta(hours=9))
SCHEMA_VERSION = 1
DEFAULT_OFFICIAL = "grosmimi_jp"     # 공식계정 = 크리에이터 영상 아님 (--official 로 변경)
DEFAULT_HOLD_HOURS = 72              # 세은 2026-12-09: 게시 후 72시간 오가닉 뒤 GMV Max 투입
ENV_KEYS = ("TIKTOK_SHOP_JP_APP_KEY", "TIKTOK_SHOP_JP_APP_SECRET",
            "TIKTOK_SHOP_JP_ACCESS_TOKEN", "TIKTOK_SHOP_JP_REFRESH_TOKEN")
RETRIES = 4
CALL_GAP_SEC = 1.5                    # 분석 API 앱 그룹 요청 한도(429) 회피용 호출 간격


def load_env():
    if not os.path.exists(ENV_PATH):
        raise RuntimeError(f".env 없음: {ENV_PATH}")
    env = {}
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    missing = [k for k in ENV_KEYS if not env.get(k)]
    if missing:
        raise RuntimeError(".env 에 값 없음: " + ", ".join(missing))
    return env


def _num(x, cast=float):
    try:
        return cast(float(x)) if x not in (None, "") else cast(0)
    except (TypeError, ValueError):
        return cast(0)


class Shop:
    def __init__(self):
        e = load_env()
        self.key = e["TIKTOK_SHOP_JP_APP_KEY"]
        self.secret = e["TIKTOK_SHOP_JP_APP_SECRET"]
        self.token = e["TIKTOK_SHOP_JP_ACCESS_TOKEN"]
        self.refresh_token = e["TIKTOK_SHOP_JP_REFRESH_TOKEN"]
        self.cipher = None

    def _sign(self, path, params, body=""):
        keys = sorted(k for k in params if k not in ("sign", "access_token"))
        base = self.secret + path + "".join(f"{k}{params[k]}" for k in keys) + body + self.secret
        return hmac.new(self.secret.encode(), base.encode(), hashlib.sha256).hexdigest()

    def _raw(self, path, extra=None):
        """HTTP 호출 1건. 네트워크 오류·5xx 는 최대 RETRIES 회 재시도(2·4초 대기)."""
        last = None
        for attempt in range(1, RETRIES + 1):
            params = {"app_key": self.key, "timestamp": int(time.time())}
            params.update(extra or {})
            params["sign"] = self._sign(path, params)
            req = urllib.request.Request(API + path + "?" + urllib.parse.urlencode(params),
                                         headers={"x-tts-access-token": self.token})
            try:
                with urllib.request.urlopen(req, timeout=40) as r:
                    return r.status, json.loads(r.read().decode())
            except urllib.error.HTTPError as ex:
                if ex.code < 500 and ex.code != 429:   # 429 = 요청 한도 초과 → 대기 후 재시도
                    try:
                        return ex.code, json.loads(ex.read().decode() or "{}")
                    except ValueError:
                        return ex.code, {}
                last = f"HTTP {ex.code}"
            except (urllib.error.URLError, socket.timeout, ConnectionError, ValueError) as ex:
                last = f"{type(ex).__name__}: {ex}"
            if attempt < RETRIES:
                print(f"  [재시도 {attempt}/{RETRIES - 1}] {path} — {last}", flush=True)
                time.sleep(5 * attempt)
        raise RuntimeError(f"{path} 네트워크 실패 ({RETRIES}회): {last}")

    def get(self, path, extra=None):
        st, d = self._raw(path, extra)
        if str(d.get("code")) == "105002":          # access token 만료 → refresh 1회
            self._refresh()
            st, d = self._raw(path, extra)
        if st != 200 or str(d.get("code")) != "0":
            raise RuntimeError(f"{path} 실패 st={st} code={d.get('code')} msg={str(d.get('message'))[:150]}")
        return d.get("data") or {}

    def _refresh(self):
        q = urllib.parse.urlencode({"app_key": self.key, "app_secret": self.secret,
                                    "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
        with urllib.request.urlopen("https://auth.tiktok-shops.com/api/v2/token/refresh?" + q, timeout=40) as r:
            body = json.loads(r.read().decode())
        d = body.get("data") or {}
        if not d.get("access_token"):
            raise RuntimeError(f"토큰 refresh 실패: code={body.get('code')} msg={body.get('message')}")
        self.token, self.refresh_token = d["access_token"], d["refresh_token"]
        # refresh token 은 갱신 즉시 옛 값이 무효가 될 수 있어 반드시 저장. 실패하면 화면에 크게 알림.
        try:
            shutil.copy2(ENV_PATH, ENV_PATH + ".bak_tts_jp")     # 직전 .env 1벌 보관
            with open(ENV_PATH, encoding="utf-8") as f:
                lines = f.read().splitlines()
            lines = [l for l in lines if not l.startswith(("TIKTOK_SHOP_JP_ACCESS_TOKEN=", "TIKTOK_SHOP_JP_REFRESH_TOKEN="))]
            lines += ["TIKTOK_SHOP_JP_ACCESS_TOKEN=" + self.token, "TIKTOK_SHOP_JP_REFRESH_TOKEN=" + self.refresh_token]
            tmp = ENV_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.replace(tmp, ENV_PATH)                            # 원자적 교체
        except OSError as ex:
            raise RuntimeError(f"새 토큰을 .env 에 저장 못 함({ex}) — 다음 실행 전 수동 확인 필요")
        print("  [token] refresh 완료 → .env 갱신 (직전본 .env.bak_tts_jp)", flush=True)

    def shop_cipher(self):
        if not self.cipher:
            shops = self.get("/authorization/202309/shops").get("shops") or []
            jp = [s for s in shops if s.get("region") == "JP"] or shops
            if not jp:
                raise RuntimeError("승인된 샵 없음")
            self.cipher = jp[0]["cipher"]
        return self.cipher


def post_time_from_id(video_id):
    """TikTok 영상 ID 상위 32비트 = 업로드 시각(UTC 초). 숫자가 아니거나 범위 밖이면 None + 경고."""
    try:
        t = datetime.fromtimestamp(int(video_id) >> 32, timezone.utc).astimezone(JST)
    except (TypeError, ValueError, OverflowError, OSError):
        print(f"  [경고] 영상 ID로 게시 시각 계산 불가: {video_id}", flush=True)
        return None
    if not (2016 <= t.year <= datetime.now(JST).year + 1):
        print(f"  [경고] 영상 ID 시각이 비정상({t.isoformat()}): {video_id}", flush=True)
        return None
    return t


def list_videos(shop, start, end):
    """[start, end) 기간에 성과가 잡힌 영상 전체. API 창은 60일 이하라 나눠 부른다."""
    out = {}
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=59), end)
        tok = ""
        while True:
            extra = {"shop_cipher": shop.shop_cipher(), "page_size": 50,
                     "start_date_ge": cur.isoformat(), "end_date_lt": nxt.isoformat(),
                     "sort_field": "gmv", "sort_order": "DESC", "currency": "LOCAL"}
            if tok:
                extra["page_token"] = tok
            d = shop.get("/analytics/202409/shop_videos/performance", extra)
            for v in d.get("videos") or []:
                out.setdefault(str(v.get("id")), v)
            tok = d.get("next_page_token") or ""
            if not tok:
                break
        cur = nxt
    return out


def video_daily(shop, vid, start, end):
    d = shop.get(f"/analytics/202409/shop_videos/{vid}/performance",
                 {"shop_cipher": shop.shop_cipher(), "start_date_ge": start.isoformat(),
                  "end_date_lt": end.isoformat(), "granularity": "1D", "currency": "LOCAL"})
    perf = d.get("performance") or {}
    rows = []
    for iv in perf.get("intervals") or []:
        if "views" not in iv:          # 아직 집계 안 된 날(빈 구간)은 건너뜀
            continue
        ctr = _num(iv.get("click_through_rate"))
        rows.append({"date": iv.get("start_date"),
                     "views": _num(iv.get("views"), int),
                     "ctr": ctr if ctr >= 0 else None,   # API가 값 없음을 -1로 돌려줌 (2026-12-11 확인)
                     "gmv": _num((iv.get("gmv") or {}).get("amount")),
                     "buyers_avg": _num(iv.get("daily_avg_buyers"))})
    return {"daily": rows, "engagement": d.get("engagement_data") or {},
            "latest_available_date": d.get("latest_available_date")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60, help="영상 목록을 찾을 기간(일)")
    ap.add_argument("--hold-hours", type=int, default=DEFAULT_HOLD_HOURS, help="오가닉 보류 시간(기본 72)")
    ap.add_argument("--official", default=DEFAULT_OFFICIAL, help="공식계정 username(쉼표 구분) — 크리에이터 아님")
    ap.add_argument("--out", default=os.path.join(BASE_DIR, "data", "tts_jp_videos.json"))
    a = ap.parse_args()
    official = {x.strip() for x in a.official.split(",") if x.strip()}
    hold = a.hold_hours

    now = datetime.now(JST)
    end = now.date() + timedelta(days=1)
    start = end - timedelta(days=a.days)
    shop = Shop()
    found = list_videos(shop, start, end)          # 목록 실패 = 수집 불가 → 예외로 종료(무음 실패 금지)
    print(f"영상 {len(found)}개 발견 ({start} ~ {end - timedelta(days=1)})", flush=True)

    videos, problems, latest = [], [], None
    for vid, v in found.items():
        user = v.get("username") or ""
        api_pt = v.get("video_post_time")
        pt = None
        if api_pt:
            try:
                pt = datetime.strptime(api_pt, "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST)
            except ValueError:
                print(f"  [경고] video_post_time 형식 이상({api_pt}) → 영상 ID로 계산: {vid}", flush=True)
        if pt is None:
            pt = post_time_from_id(vid)
        if pt is None:                              # 게시 시각을 모르면 72h 판정 불가 → 건너뛰고 기록
            problems.append({"video_id": vid, "username": user, "reason": "게시 시각 확인 불가"})
            continue
        time.sleep(CALL_GAP_SEC)
        daily_ok = True
        try:
            d = video_daily(shop, vid, pt.date(), end)
        except RuntimeError as ex:                  # 영상 1건 실패가 전체를 멈추지 않게 — 기록하고 계속
            problems.append({"video_id": vid, "username": user, "reason": f"일별 성과 조회 실패: {ex}"})
            d = {"daily": [], "engagement": {}, "latest_available_date": None}
            daily_ok = False
        if d["latest_available_date"]:
            latest = max(filter(None, [latest, d["latest_available_date"]]))
        first3 = d["daily"][:3]
        hours = (now - pt).total_seconds() / 3600
        eng = d["engagement"] or {}
        videos.append({
            "video_id": vid,
            "username": user,
            "is_creator": user not in official,
            "products": [{"id": p.get("id"), "name": p.get("name")} for p in v.get("products") or []],
            "title": (v.get("title") or "")[:200],
            "post_time_jst": pt.strftime("%Y-%m-%d %H:%M"),
            "post_time_source": "api" if api_pt else "video_id",
            "hours_since_post": round(hours, 1),
            "hold_until_jst": (pt + timedelta(hours=hold)).strftime("%Y-%m-%d %H:%M"),
            "past_hold": hours >= hold,
            "daily_ok": daily_ok,
            "organic_first3d": None if not daily_ok else {
                "days_counted": len(first3),
                "views": sum(r["views"] or 0 for r in first3),
                "gmv": round(sum(r["gmv"] or 0 for r in first3), 2),
                "ctr_avg": (round(sum(c) / len(c), 4)
                            if (c := [r["ctr"] for r in first3 if r["ctr"] is not None]) else None),
            },
            "totals": {"views": _num(eng.get("total_views"), int) if daily_ok else None,
                       "likes": _num(eng.get("total_likes"), int) if daily_ok else None,
                       "comments": _num(eng.get("total_comments"), int) if daily_ok else None,
                       "gmv_window": _num((v.get("gmv") or {}).get("amount")),
                       "units_sold_window": _num(v.get("units_sold"), int)},
            "daily": d["daily"],
        })
        x = videos[-1]
        f3 = x["organic_first3d"]
        print(f"  {user:20s} {vid} 게시 {x['post_time_jst']} · {x['hours_since_post']}h · "
              f"첫3일 조회 {f3['views'] if f3 else '조회 실패'}", flush=True)

    videos.sort(key=lambda x: x["post_time_jst"], reverse=True)
    out = {"schema_version": SCHEMA_VERSION,
           "generated_at_jst": now.strftime("%Y-%m-%d %H:%M"),
           "source": "TikTok Shop JP Partner API analytics/202409 shop_videos (읽기 전용)",
           "window": [start.isoformat(), (end - timedelta(days=1)).isoformat()],
           "latest_available_date": latest,
           "hold_hours": hold,
           "official_accounts": sorted(official),
           "note": ("성과는 1~2일 지연. 게시 시각=API(JST), 없으면 영상 ID. organic_first3d=게시일 포함 첫 3개 일별 구간 합계. "
                    "totals.gmv_window/units_sold_window=수집 기간(window) 합계."),
           "videos": videos,
           "problems": problems}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    tmp = a.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, a.out)
    n_cr = sum(1 for v in videos if v["is_creator"])
    n_ready = sum(1 for v in videos if v["is_creator"] and v["past_hold"])
    print(f"저장: {a.out} (영상 {len(videos)}개 · 크리에이터 {n_cr}개 · {hold}h 경과 크리에이터 {n_ready}개 · "
          f"문제 {len(problems)}건)", flush=True)
    if problems:
        for pr in problems:
            print(f"  [문제] {pr['username']} {pr['video_id']}: {pr['reason']}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:          # 무음 실패 금지
        print(f"[실패] {type(ex).__name__}: {ex}", flush=True)
        sys.exit(1)
