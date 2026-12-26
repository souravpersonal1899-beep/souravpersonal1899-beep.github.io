"""Choose an editorial direction using bounded YouTube searches and own-channel analytics.
No competitor titles, scripts, raw analytics or invented popularity metrics enter the AI prompt.
"""
import argparse
import datetime as dt
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
THEMES = ["family", "kindness", "honesty", "friendship", "social", "perseverance"]
KEYWORDS = {
    "family": "আবেগঘন পারিবারিক গল্প", "kindness": "মানবিক জীবনের গল্প",
    "honesty": "বিশ্বাস ও প্রতারণার গল্প", "friendship": "সম্পর্কের গল্প",
    "social": "বাস্তব জীবনের শিক্ষণীয় গল্প", "perseverance": "জীবন সংগ্রামের গল্প",
}
# Broad editorial inspirations, not ready-made plots. Rotate within the selected theme.
ANGLES = {
    "family": ["মা-বাবার নিঃশব্দ ত্যাগ", "সম্পত্তি ও ভাইবোনের সম্পর্ক", "দূরে থাকা সন্তানের অপরাধবোধ", "দাম্পত্যের অবহেলা ও পারস্পরিক সম্মান", "বৃদ্ধ মানুষের আত্মসম্মান"],
    "kindness": ["অপরিচিতকে সাহায্যের ব্যক্তিগত মূল্য", "অভাবের মধ্যেও মর্যাদা", "ক্ষমা করার সীমা ও সাহস", "প্রতিদানের আশা ছাড়া পাশে থাকা", "অসুস্থ প্রতিবেশীর নিঃসঙ্গতা"],
    "honesty": ["বিশ্বাস হারানোর পর তা ফিরে পাওয়া", "নিজের ভুল স্বীকারের কঠিন সিদ্ধান্ত", "পরিবারে গোপন রাখা সত্য", "লোভ ও বিবেকের দ্বন্দ্ব", "অন্যায় অভিযোগ ও আত্মসম্মান"],
    "friendship": ["পুরোনো বন্ধুত্বে দূরত্ব", "অর্থকষ্টে সম্পর্কের পরীক্ষা", "কাজের ব্যস্ততায় কাছের মানুষকে হারানো", "ভুল বোঝাবুঝি ও দ্বিতীয় সুযোগ", "ঈর্ষার বদলে সহমর্মিতা"],
    "social": ["টাকার চেয়ে মানুষের মর্যাদা", "দেনার চাপ ও পারিবারিক সিদ্ধান্ত", "প্রবাসী জীবনের একাকিত্ব", "শ্রমের সম্মান", "ছোট ব্যবসার নৈতিক সংকট"],
    "perseverance": ["ব্যর্থতার পর বাস্তবসম্মত নতুন শুরু", "স্বপ্ন ও পরিবারের দায়িত্ব", "কর্মজীবনের কঠিন সিদ্ধান্ত", "বয়স পেরিয়েও নতুন শেখা", "সুযোগ হারিয়ে আবার চেষ্টা"],
}
SCOPES = ["https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly",
          "https://www.googleapis.com/auth/youtube.upload"]


def credentials():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    raw = os.getenv("YOUTUBE_TOKEN_JSON", "")
    if not raw:
        raise RuntimeError("Missing Project 02 repository secret YOUTUBE_TOKEN_JSON")
    try:
        c = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
        if not c.valid:
            c.refresh(Request())
        if not c.valid:
            raise ValueError("Token invalid")
        if c.granted_scopes and not set(SCOPES).issubset(c.granted_scopes):
            raise ValueError("Missing required OAuth scopes")
    except Exception:
        raise RuntimeError("YouTube OAuth invalid or expired; reconnect Project 02") from None
    return c


def verify_channel(c):
    from googleapiclient.discovery import build
    expected = os.getenv("EXPECTED_CHANNEL_ID", "").strip()
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", expected):
        raise RuntimeError("Set EXPECTED_CHANNEL_ID to the exact new channel ID")
    yt = build("youtube", "v3", credentials=c, cache_discovery=False)
    data = yt.channels().list(part="id,snippet,contentDetails", mine=True).execute()
    items = data.get("items", [])
    if len(items) != 1 or items[0]["id"] != expected:
        raise RuntimeError("OAuth channel mismatch or ambiguous account: upload blocked")
    return yt, items[0]


def own_analytics(c, history, yt=None):
    from googleapiclient.discovery import build
    api = build("youtubeAnalytics", "v2", credentials=c, cache_discovery=False)
    today = dt.date.today()
    result = api.reports().query(
        ids="channel==MINE", startDate=str(today-dt.timedelta(days=35)),
        endDate=str(today-dt.timedelta(days=3)), dimensions="video",
        metrics="views,averageViewPercentage", sort="-views",
        maxResults=100).execute()
    # Match locally authored titles with fresh API metadata in memory.
    # Do not retain YouTube video IDs or analytics values in Git history.
    known_titles = {x["title"]: x.get("theme") for x in history.get("uploads", [])
                    if isinstance(x.get("title"), str) and x.get("theme") in THEMES}
    reported = [(vid, retention) for vid, views, retention in result.get("rows") or []
                if views >= 30]
    if not known_titles or not reported:
        return None
    if yt is None:
        yt = build("youtube", "v3", credentials=c, cache_discovery=False)
    fresh_titles = {}
    for start in range(0, len(reported), 50):
        batch = reported[start:start+50]
        data = yt.videos().list(part="snippet", id=",".join(vid for vid, _ in batch)).execute()
        for item in data.get("items", []):
            fresh_titles[item.get("id")] = item.get("snippet", {}).get("title")
    rows = []
    for vid, retention in reported:
        theme = known_titles.get(fresh_titles.get(vid))
        if theme in THEMES:
            rows.append((theme, retention))
    # The API sorts top-video reports by views; sort actual retention locally.
    rows.sort(key=lambda row: row[1], reverse=True)
    # Use actual reported retention, not an invented score. Require repeated observations.
    qualified = {t for t in THEMES if sum(1 for th, _ in rows if th == t) >= 2}
    return next((t for t, _ in rows if t in qualified), None)


def research_topics(yt, eligible, own_channel):
    """Six bounded searches at most; recent medium-length Bengali videos.
    View counts are used as supplied by the API; not search volume or a trend prediction.
    """
    after = (dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=30)).isoformat().replace("+00:00", "Z")
    ids = {}
    for theme in eligible:
        res = yt.search().list(part="snippet", type="video",
            q="বাংলা অ্যানিমেশন গল্প " + KEYWORDS[theme], regionCode="BD",
            relevanceLanguage="bn", videoDuration="medium", order="viewCount",
            publishedAfter=after, maxResults=5, safeSearch="moderate").execute()
        for item in res.get("items", []):
            sn = item.get("snippet", {})
            if sn.get("channelId") == own_channel or not re.search(r"[\u0980-\u09ff]", sn.get("title", "")):
                continue
            vid = item.get("id", {}).get("videoId")
            if vid:
                ids.setdefault(vid, set()).add(theme)
    if not ids:
        return None
    stats = yt.videos().list(part="statistics", id=",".join(ids)).execute()
    # Ignore IDs matching multiple themes, to avoid ambiguous signals.
    candidates = [(int(x.get("statistics", {}).get("viewCount", 0)), next(iter(ids[x["id"]])))
                  for x in stats.get("items", []) if x.get("id") in ids and len(ids[x["id"]]) == 1]
    return max(candidates)[1] if candidates and max(candidates)[0] > 0 else None


def safe_api_error(exc):
    """Expose useful error codes without printing URLs, credentials or API data."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    if not isinstance(status, int) or not 100 <= status <= 599:
        return "Non-HTTP API or local client error"
    reason = None
    allowed = {
        "accessNotConfigured", "SERVICE_DISABLED", "API_DISABLED",
        "insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
        "forbidden", "permissionDenied", "PERMISSION_DENIED",
        "quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded",
        "userRateLimitExceeded", "RESOURCE_EXHAUSTED",
        "badRequest", "invalidParameter", "invalidValue", "INVALID_ARGUMENT",
        "unauthorized", "authError", "UNAUTHENTICATED", "NO_DATA",
        "backendError", "internalError", "UNAVAILABLE",
    }
    try:
        err = json.loads(exc.content).get("error", {})
        for entry in list(err.get("errors", [])) + list(err.get("details", [])):
            if isinstance(entry, dict) and entry.get("reason") in allowed:
                reason = entry["reason"]
                break
        if not reason and err.get("status") in allowed:
            reason = err["status"]
    except (AttributeError, TypeError, ValueError):
        pass
    return f"HTTP {status}" + (f" ({reason})" if reason else "")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--connect", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    history = json.loads((ROOT/"history.json").read_text(encoding="utf-8"))
    recent = [x.get("theme") for x in history.get("uploads", [])[-8:]]
    minimum = min(recent.count(t) for t in THEMES)
    eligible = [t for t in THEMES if recent.count(t) == minimum]
    focus = eligible[0]
    mode = "exploration"
    if os.getenv("YOUTUBE_TOKEN_JSON") and os.getenv("EXPECTED_CHANNEL_ID"):
        try:
            c = credentials()
            yt, ch = verify_channel(c)
        except Exception:
            if args.connect or os.getenv("MODE") == "publish":
                raise
            print("Channel authentication unavailable for preview; use local rotation.")
        else:
            try:
                retained = own_analytics(c, history, yt)
                print("Own-channel Analytics read succeeded.")
            except Exception as exc:
                if args.connect:
                    raise RuntimeError("Analytics check failed: " + safe_api_error(exc) + "; check YouTube Analytics API and OAuth scope") from None
                retained = None
                print("Analytics unavailable:", safe_api_error(exc))
            try:
                researched = research_topics(yt, eligible, ch["id"])
                print("Recent public video search succeeded.")
            except Exception as exc:
                if args.connect:
                    raise RuntimeError("YouTube search check failed: " + safe_api_error(exc) + "; check Data API and quota") from None
                researched = None
                print("Public search unavailable:", safe_api_error(exc))
            # Every third episode explores an underrepresented theme.
            if retained and len(history.get("uploads", [])) % 3 != 2 and recent[-2:] != [retained, retained]:
                focus, mode = retained, "own-channel-retention"
            elif researched:
                focus, mode = researched, "recent-public-video-research"
            if args.connect:
                print("Project 02 connection: channel identity, analytics and public search verified; no upload or Gemini call.")
    elif args.connect:
        raise RuntimeError("Set EXPECTED_CHANNEL_ID and YOUTUBE_TOKEN_JSON first")
    strategy = {
        "mode": mode, "suggested_theme": focus,
        "keyword_seed": KEYWORDS[focus],
        "audience": "Bangla-speaking adult general audience, not child-directed",
        "story_angle": ANGLES[focus][sum(1 for x in history.get("uploads", []) if x.get("theme") == focus) % len(ANGLES[focus])],
        "note": "Use this as editorial inspiration only. Produce an original story with a specific new conflict. "
                "Public search is a small sample, not search volume or a viral forecast.",
    }
    (OUT/"strategy.json").write_text(json.dumps(strategy, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Editorial strategy:", mode, focus, flush=True)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"\n## Topic strategy\n- Source: {mode}\n- Theme: {focus}\n- Keyword seed: {KEYWORDS[focus]}\n- Story angle: {strategy['story_angle']}\n")
            if args.connect:
                f.write("- New channel identity, Analytics and public video search verified. No upload or Gemini request.\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if getattr(getattr(exc, "resp", None), "status", None) is not None:
            raise SystemExit("YouTube API error: " + safe_api_error(exc)) from None
        raise
