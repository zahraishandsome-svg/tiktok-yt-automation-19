"""Daily upload plan for a series channel with a small library (Hungry Cousins, owner 19 Dec 2026:
"long daily ... ya ek din chor k ... shorts bhi 1 ya 2 woh bhi Api decide krega depending on situation").

Once per UTC day (the first slot that runs decides) Claude looks at the stock, the creator's pace and how
our latest uploads are doing, and decides: a long episode today or not, and 0-2 Shorts. Hard limits in
code keep it sane. Stored in data/daily_plan.json by UTC date (committed with the DB).
"""
import json
import logging
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import db

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
PLAN_FILE = ROOT / "data" / "daily_plan.json"
LEDGER = ROOT / "data" / "shorts_used.json"
PASSED = ROOT / "data" / "shorts_passed.json"

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["long_today", "shorts_today", "why"],
    "properties": {
        "long_today": {"type": "boolean"},
        "shorts_today": {"type": "integer"},
        "why": {"type": "string"},
    },
}

SYSTEM = """You plan ONE day of uploads for a YouTube channel that reposts a TikTok creator's food-competition
series IN EPISODE ORDER: long episodes (3-12 min) as normal videos, and Shorts (the creators' own short clips,
or 25-60 s moments we cut from episodes that are already on the channel). Goal: grow the channel with a steady
presence - never run dry, never flood the audience, give each long episode room to get views.
Decide from today's numbers:
- long_today: put the next long episode up today? Usual rhythm: every 2nd day while more than 10 episodes are
  waiting; every 3rd day when 10 or fewer are waiting; once we have caught up with the creator, each new episode
  the day after it appears. Go faster only when recent long episodes clearly beat our Shorts and stock allows;
  slower when the last long is still gaining views fast.
- shorts_today: 0, 1 or 2. Usually 1. 2 only when the Shorts ready to post cover well over 30 days at 1 a day and
  recent Shorts are doing well. 0 only when nothing is ready or the stock is nearly empty and the creator is slow.
- why: 1-2 sentences naming the numbers that decided it."""


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
    except (OSError, ValueError):
        return default


def _views(ids):
    key = os.environ.get("YT_API_KEY")
    out = {}
    if not key or not ids:
        return out
    for i in range(0, len(ids), 50):
        url = ("https://www.googleapis.com/youtube/v3/videos?part=statistics&id=" + ",".join(ids[i:i + 50])
               + "&key=" + key)
        try:
            for it in json.load(urllib.request.urlopen(url, timeout=30)).get("items", []):
                out[it["id"]] = int(it["statistics"].get("viewCount", 0))
        except Exception as exc:  # noqa: BLE001
            logger.warning("views lookup failed: %s", str(exc)[:200])
    return out


def facts(channel) -> dict:
    from . import channel_runner as cr
    cid = channel["id"]
    pool = cr.series_pool(channel, live=True)
    posted = {str(x) for x in db.get_posted_video_ids(cid, upload_mode="story_order")}
    longs = cr.long_queue(channel, pool, posted)
    nxt = (longs[0].get("timestamp") or 0) if longs else None
    cfg = cr._viral_cfg(channel)
    max_short = float(channel.get("shorts_max_seconds", 180))
    originals = [e for e in pool.values() if e["id"] not in posted
                 and (e.get("view_count") or 0) >= cfg["short_min_views"]
                 and cr._kind_ok("short", e.get("duration"), cfg, max_short)
                 and not cr._caption_is_ad(channel, f"{e.get('title') or ''} {e.get('description') or ''}")
                 and (e.get("timestamp") or 0) >= cr._iso_ts(cr._story_cfg(channel)["start_date"])]
    orig_now = [e for e in originals if nxt is None or (e.get("timestamp") or 0) <= nxt]

    con = db.get_connection()
    rows = [dict(r) for r in con.execute(
        "SELECT tiktok_video_id, youtube_video_id, format_type, posted_at, tiktok_title FROM posted_videos "
        "WHERE channel_id=? AND status='uploaded' AND youtube_video_id IS NOT NULL ORDER BY posted_at DESC",
        (cid,)).fetchall()]
    now = time.time()

    def age_days(r):
        try:
            return (now - datetime.fromisoformat(r["posted_at"]).replace(tzinfo=timezone.utc).timestamp()) / 86400
        except (TypeError, ValueError):
            return 999.0

    long_rows = [r for r in rows if r["format_type"] == "longform"]
    short_rows = [r for r in rows if r["format_type"] != "longform"]
    days_long = min([age_days(r) for r in long_rows], default=None)
    days_short = min([age_days(r) for r in short_rows], default=None)

    ledger, passed = _load(LEDGER, []), _load(PASSED, {})
    # cut Shorts made + uploaded on the laptop (owner 19 Dec 2026) are recorded in data/laptop_cuts.json
    lap = _load(ROOT / "data" / "laptop_cuts.json", {"cuts": [], "exhausted": {}})
    ledger = ledger + [{"src": c.get("src"), "date": c.get("date")} for c in lap.get("cuts", [])]
    passed = {**passed, **lap.get("exhausted", {})}
    lap_days = [(now - datetime.fromisoformat(c["date"] + "T16:00:00+00:00").timestamp()) / 86400
                for c in lap.get("cuts", []) if c.get("date")]
    if lap_days:
        days_short = min([x for x in [days_short] if x is not None] + [max(0.0, min(lap_days))])
    per_ep = int(channel.get("cuts_per_episode", 3))
    cut_cap = 0
    if channel.get("cut_shorts"):
        for r in long_rows:
            t = str(r["tiktok_video_id"])
            if t in passed:
                continue
            cut_cap += max(0, per_ep - sum(1 for e in ledger if e.get("src") == t))

    recent = rows[:12]
    views = _views([r["youtube_video_id"] for r in recent])
    perf = [{"kind": "long" if r["format_type"] == "longform" else "short",
             "hours_up": round(age_days(r) * 24), "views": views.get(r["youtube_video_id"]),
             "title": (r.get("tiktok_title") or "")[:70]} for r in recent]

    def day(ts):
        return datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None

    creator_longs = [e for e in pool.values() if cr._kind_ok("long", e.get("duration"), cfg, max_short)]
    last60 = [e for e in creator_longs if (e.get("timestamp") or 0) > now - 60 * 86400]
    return {
        "date_utc": _today(),
        "long_episodes_waiting": len(longs),
        "next_long_episode": (longs[0].get("title") or "")[:90] if longs else None,
        "next_long_posted_by_creator": day(nxt),
        "creator_newest_long": day(max([e.get("timestamp") or 0 for e in creator_longs], default=0)),
        "creator_long_episodes_per_week_last_60_days": round(len(last60) / (60 / 7), 2),
        "days_since_our_last_long": None if days_long is None else round(days_long, 1),
        "days_since_our_last_short": None if days_short is None else round(days_short, 1),
        "own_short_clips_ready_now": len(orig_now),
        "own_short_clips_waiting_later_in_the_series": len(originals) - len(orig_now),
        "cut_shorts_enabled": bool(channel.get("cut_shorts")),
        "cut_shorts_made_on": "laptop" if channel.get("cut_shorts") == "laptop" else "cloud",
        "cut_shorts_still_possible_from_posted_episodes": cut_cap,
        "longs_uploaded_total": len(long_rows),
        "shorts_uploaded_total": len(short_rows),
        "our_latest_uploads": perf,
    }


def _limits(f: dict, long_today: bool, shorts: int) -> tuple:
    notes = []
    stock_long = f["long_episodes_waiting"]
    dl = f["days_since_our_last_long"]
    if stock_long == 0 and long_today:
        long_today = False
        notes.append("no long episode waiting")
    if stock_long > 0 and (dl is None or dl >= 3.5) and not long_today:
        long_today = True
        notes.append("4th day without a long - forced")
    if dl is not None and dl < 0.5 and long_today:
        long_today = False
        notes.append("a long already went up today")
    ready = f["own_short_clips_ready_now"] + (f["cut_shorts_still_possible_from_posted_episodes"]
                                              if f["cut_shorts_enabled"] else 0)
    s = max(0, min(2, int(shorts)))
    if s > ready:
        s = ready
        notes.append(f"only {ready} Shorts ready")
    if s == 0 and ready > 0 and (f["days_since_our_last_short"] is None or f["days_since_our_last_short"] >= 1.5):
        s = 1
        notes.append("2nd day without a Short - forced 1")
    return long_today, s, notes


def decide(channel) -> dict:
    f = facts(channel)
    try:
        from . import claude_call
        ans = claude_call.structured(SYSTEM, "Today's numbers:\n" + json.dumps(f, ensure_ascii=False, indent=1),
                                     SCHEMA, max_tokens=2000, effort="low", timeout=300)
        long_today, shorts, why, by = bool(ans["long_today"]), int(ans["shorts_today"]), ans["why"], "claude"
    except Exception as exc:  # noqa: BLE001 - every upload still needs Claude; this only sets the rhythm
        logger.warning("plan: Claude unavailable (%s) - default rhythm", str(exc)[:200])
        dl = f["days_since_our_last_long"]
        gap = 2 if f["long_episodes_waiting"] > 10 else 3
        long_today = f["long_episodes_waiting"] > 0 and (dl is None or dl >= gap - 0.5)
        shorts, why, by = 1, "Claude unavailable - default rhythm", "default"
    long_today, shorts, notes = _limits(f, long_today, shorts)
    plan = {"long": long_today, "shorts": shorts, "why": why + (" | limits: " + "; ".join(notes) if notes else ""),
            "by": by, "facts": f, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    logger.info("[%s] DAILY PLAN %s: long=%s shorts=%d (%s) - %s", channel["id"], f["date_utc"], long_today, shorts,
                by, plan["why"])
    return plan


def get(channel, dry_run: bool = False) -> dict:
    """Today's plan (decided once per UTC day). A dry run decides but does not store it."""
    plans = _load(PLAN_FILE, {})
    d = _today()
    if d in plans:
        return plans[d]
    plan = decide(channel)
    if not dry_run and os.environ.get("DRY_RUN", "").lower() != "true":
        plans[d] = plan
        keep = dict(sorted(plans.items())[-60:])
        PLAN_FILE.parent.mkdir(parents=True, exist_ok=True)
        PLAN_FILE.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
    return plan
