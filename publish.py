"""Quality gates and exact-channel publication. No upload before explicit authorization."""
import argparse
import datetime as dt
import json
import os
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo
from generate_story import validate_story, approved, similar
from channel_strategy import credentials, verify_channel, safe_api_error
from generate_voice import MODELS

ROOT = Path(__file__).resolve().parent
OUT = ROOT/"output"
HISTORY = ROOT/"history.json"
BD = ZoneInfo("Asia/Dhaka")


def bangladesh_day(now=None):
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(BD).date()


def scheduled_release(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    date = bangladesh_day(now)
    local = dt.datetime.combine(date, dt.time(20, 0), tzinfo=BD)
    if local-now < dt.timedelta(minutes=15):
        raise RuntimeError("Too late to safely schedule today's 8 PM BD publication; no new upload")
    return local.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def preflight():
    story = json.loads((OUT/"story.json").read_text(encoding="utf-8"))
    history = json.loads(HISTORY.read_text(encoding="utf-8"))
    require_local_history(history)
    validate_story(story, history)
    review = json.loads((OUT/"review.json").read_text(encoding="utf-8"))
    if not approved(review):
        raise RuntimeError("Missing passing editorial review")
    if os.getenv("MODE") == "publish" and (story.get("preview_only") or review.get("source") != "live Gemini editor"):
        raise RuntimeError("Preview-only or non-live story cannot publish")
    voice = json.loads((OUT/"voice_report.json").read_text(encoding="utf-8"))
    turns = sum(len(s["lines"]) for s in story["scenes"])
    models = voice.get("voice_models", {})
    if (voice.get("edge_fallback") is not False or not models or
        not set(models).issubset(MODELS) or sum(models.values()) != turns or
        voice.get("alignment") != "word-timestamp verified" or
        not 1 <= voice.get("tts_requests", 0) <= 10):
        raise RuntimeError("Gemini expressive voice or transcript verification failed")
    video = OUT/"final_video.mp4"
    probe = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
            "-show_format","-of","json",str(video)]))
    streams = probe["streams"]
    v = next((x for x in streams if x["codec_type"]=="video"),{})
    a = next((x for x in streams if x["codec_type"]=="audio"),{})
    duration = float(probe["format"]["duration"])
    if ((v.get("width"), v.get("height"))!=(1920,1080) or not a or
        not 240<=duration<=600 or video.stat().st_size<10000 or
        abs(duration-float(voice.get("duration_seconds",0)))>2):
        raise RuntimeError("Final video validation failed")
    thumb = OUT/"thumbnail.jpg"
    if not thumb.exists() or not 1000<=thumb.stat().st_size<=2*1024*1024:
        raise RuntimeError("Missing or invalid thumbnail")
    print("Quality gate: 1080p; verified Gemini voice;",round(duration,1),"s; editorial score",review["score"],flush=True)
    return story, history, video


def check_setting():
    child = os.getenv("MADE_FOR_KIDS","").strip().lower()
    if child != "false":
        raise RuntimeError("Project 02 targets an adult general audience; set MADE_FOR_KIDS=false")
    return False


def verify_day(history, items, date):
    if any(x.get("date")==date.isoformat() for x in history.get("uploads",[])):
        raise RuntimeError("A Project 02 video was already uploaded today")
    for item in items:
        value = item.get("snippet",{}).get("publishedAt")
        if value and bangladesh_day(dt.datetime.fromisoformat(value.replace("Z","+00:00"))) == date:
            raise RuntimeError("New channel already has an upload today; check YouTube Studio")


def require_local_history(history):
    # Existing API IDs in Git history cannot be removed simply by a new commit.
    if history.get("uploaded_video_ids") or any("id" in record for record in history.get("uploads", [])):
        raise RuntimeError("Legacy API IDs in history: remove stored copies and Git history before publishing")


def save_history(story,history,date,release):
    require_local_history(history)
    history.pop("uploaded_video_ids", None)
    history.setdefault("topics",[]).append(story["topic"])
    history.setdefault("titles",[]).append(story["title"])
    history.setdefault("uploads",[]).append({"title":story["title"],"theme":story["theme"],"date":date.isoformat(),
                                           "requested_publish_at":release})
    for k in ("topics","titles","uploads"):
        history[k]=history[k][-500:]
    tmp = HISTORY.with_suffix(".tmp")
    tmp.write_text(json.dumps(history,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(HISTORY)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--validate",action="store_true")
    p.add_argument("--auth-check",action="store_true")
    args = p.parse_args()
    if args.auth_check:
        check_setting()
        _, ch = verify_channel(credentials())
        print("Project 02 exact-channel OAuth verified.", flush=True)
        # Check scheduled-run prerequisites before wasting scarce TTS quota.
        if os.getenv("MODE") == "publish":
            history = json.loads(HISTORY.read_text(encoding="utf-8"))
            require_local_history(history)
            yt, ch = verify_channel(credentials())
            items = yt.playlistItems().list(part="snippet",playlistId=ch["contentDetails"]["relatedPlaylists"]["uploads"],maxResults=10).execute().get("items",[])
            verify_day(history,items,bangladesh_day())
            if os.getenv("SCHEDULED_RUN") == "true":
                if bangladesh_day() < dt.date.fromisoformat(os.getenv("AUTO_START_DATE") or "2026-12-26"):
                    raise RuntimeError("Automatic start date has not arrived")
                scheduled_release()
        return
    story, history, video = preflight()
    if args.validate:
        return
    if os.getenv("MODE") != "publish":
        raise RuntimeError("Explicit publish mode required")
    from googleapiclient.http import MediaFileUpload
    child = check_setting()
    yt,ch = verify_channel(credentials())
    playlist = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = yt.playlistItems().list(part="snippet",playlistId=playlist,maxResults=50).execute().get("items",[])
    date=bangladesh_day()
    verify_day(history,items,date)
    if any(similar(story["title"],x["snippet"]["title"]) for x in items):
        raise RuntimeError("Recent channel title duplicates this story")
    release = scheduled_release() if os.getenv("SCHEDULED_RUN")=="true" else None
    status = {"privacyStatus":"private" if release else "public","selfDeclaredMadeForKids":child}
    if release: status["publishAt"]=release
    description = (story["description"]+"\n\n"+" ".join(story["hashtags"]))[:4900]
    body = {"snippet":{"title":story["title"],"description":description,"tags":story["tags"],"categoryId":"24",
                       "defaultLanguage":"bn","defaultAudioLanguage":"bn"},"status":status}
    upload=yt.videos().insert(part="snippet,status",body=body,media_body=MediaFileUpload(str(video),mimetype="video/mp4",chunksize=8*1024*1024,resumable=True))
    result=None
    while result is None:
        progress,result=upload.next_chunk(num_retries=2)
        if progress: print("Upload:",round(progress.progress()*100),"%",flush=True)
    video_id=result["id"]
    # Persist before thumbnail/status verification; never upload again merely because those fail.
    save_history(story,history,date,release)
    print("Video inserted. Check Project 02 YouTube Studio > Content.",flush=True)
    thumb_ok=False
    try:
        yt.thumbnails().set(videoId=video_id,media_body=MediaFileUpload(str(OUT/"thumbnail.jpg"),mimetype="image/jpeg")).execute(num_retries=1)
        thumb_ok=True
    except Exception as exc:
        print("::warning::Custom thumbnail not confirmed; check channel feature eligibility in Studio:",type(exc).__name__)
    data=yt.videos().list(part="status",id=video_id).execute().get("items",[])
    actual=data[0]["status"] if data else {}
    confirmed=False
    if release:
        try:
            confirmed=(actual.get("privacyStatus")=="private" and
              dt.datetime.fromisoformat(actual["publishAt"].replace("Z","+00:00"))==
              dt.datetime.fromisoformat(release.replace("Z","+00:00")))
        except (KeyError,ValueError,TypeError): pass
    else:
        confirmed=actual.get("privacyStatus")=="public"
    summary=os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as f:
            f.write(f"\n## YouTube upload\n- Video inserted: yes (see YouTube Studio)\n- Publication confirmed: {confirmed}\n")
            f.write(f"- Requested: {release or 'public now'}\n- Custom thumbnail confirmed: {thumb_ok}\n")
    if not confirmed:
        raise RuntimeError("Upload exists but publication not confirmed; inspect Studio, do NOT re-upload")
    print("YouTube confirmed", "scheduled at 8 PM Bangladesh" if release else "public visibility", flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        if getattr(getattr(exc, "resp", None), "status", None) is not None:
            raise SystemExit("YouTube API error: " + safe_api_error(exc)) from None
        raise
