"""Posts the next due item in bot/queue.json to @onesmallprompt.ai (runs in GitHub Actions).

Only posts that the owner approved are ever added to the queue (locally, with publisher/queue.py).
Needs env IG_TOKEN (GitHub secret), IG_ID and IG_HOST. Posts at most one item per run.
Before posting it checks the account's recent posts for the same caption, so a re-run never posts twice.
"""
import datetime as dt, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
QUEUE = HERE / "queue.json"
SITE = "https://businesswomen-collab.github.io/onesmallprompt"
VER = "v27.0"
TOKEN, IG, HOST = os.environ["IG_TOKEN"], os.environ["IG_ID"], os.environ.get("IG_HOST", "graph.facebook.com")


def call(path, params=None, method="GET"):
    params = dict(params or {}, access_token=TOKEN)
    url, data = f"https://{HOST}/{VER}/{path}", None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode(errors="replace")).get("error", {})
            msg = f"{err.get('type')} {err.get('code')}: {err.get('message')}"
        except ValueError:
            msg = "unreadable error body"
        raise RuntimeError(f"{method} {path} -> HTTP {e.code} {msg}") from None


def live(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=30) as r:
            return r.status == 200
    except urllib.error.URLError:
        return False


def wait_ready(cid):
    for _ in range(60):
        s = call(cid, {"fields": "status_code"}).get("status_code")
        if s == "FINISHED":
            return
        if s in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {cid} status {s}")
        time.sleep(5)
    raise RuntimeError(f"container {cid} not ready after 5 minutes")


def already_posted(caption):
    for m in call(f"{IG}/media", {"fields": "id,caption,permalink", "limit": 15}).get("data", []):
        if (m.get("caption") or "").strip() == caption.strip():
            return m
    return None


def publish(item, caption, alt):
    name = item["name"]
    if item["type"] == "carousel":
        n = item["slides"]
        urls = [f"{SITE}/media/{name}/{i:02d}.jpg" for i in range(1, n + 1)]
        missing = [u for u in urls if not live(u)]
        if missing:
            raise RuntimeError(f"not live: {missing[0]}")
        kids = []
        for u in urls:
            p = {"image_url": u, "is_carousel_item": "true"}
            if alt:
                p["alt_text"] = alt
            kids.append(call(f"{IG}/media", p, "POST")["id"])
        for k in kids:
            wait_ready(k)
        cid = call(f"{IG}/media", {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption}, "POST")["id"]
    elif item["type"] == "reel":
        video, cover = f"{SITE}/media/{name}/reel.mp4", f"{SITE}/media/{name}/cover.jpg"
        if not (live(video) and live(cover)):
            raise RuntimeError("reel.mp4 or cover.jpg not live")
        cid = call(f"{IG}/media", {"media_type": "REELS", "video_url": video, "cover_url": cover,
                                   "caption": caption, "share_to_feed": "true"}, "POST")["id"]
    elif item["type"] == "story":
        url = f"{SITE}/media/{name}/story.jpg"
        if not live(url):
            raise RuntimeError("story.jpg not live")
        cid = call(f"{IG}/media", {"media_type": "STORIES", "image_url": url}, "POST")["id"]
    else:
        raise RuntimeError(f"unknown type {item['type']}")
    wait_ready(cid)
    mid = call(f"{IG}/media_publish", {"creation_id": cid}, "POST")["id"]
    return mid, call(mid, {"fields": "permalink"}).get("permalink", "")


def main():
    q = json.loads(QUEUE.read_text())
    now = dt.datetime.now(dt.timezone.utc)
    due = [i for i in q["posts"] if i["status"] == "queued" and dt.datetime.fromisoformat(i["at"]) <= now]
    if not due:
        print("Nothing due. Token check:", call(IG, {"fields": "username"}).get("username"))
        return
    item = sorted(due, key=lambda i: i["at"])[0]
    cap_f = HERE / "posts" / f"{item['name']}.txt"
    caption = cap_f.read_text().strip() if item["type"] != "story" else ""
    alt_f = HERE / "posts" / f"{item['name']}.alt.txt"
    alt = alt_f.read_text().strip() if alt_f.exists() else ""
    try:
        if "[date" in caption:
            raise RuntimeError("caption still has a [date ...] placeholder")
        found = already_posted(caption) if caption else None
        if found:
            mid, link = found["id"], found.get("permalink", "")
            print("Already on the account; marking as posted.")
        else:
            mid, link = publish(item, caption, alt)
        item.update(status="posted", media_id=mid, permalink=link, posted_at=now.isoformat(timespec="seconds"))
        print("PUBLISHED", item["name"], link)
    except RuntimeError as e:
        item.update(status="error", error=str(e)[:300])
        print("ERROR", item["name"], e)
    QUEUE.write_text(json.dumps(q, indent=1) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(f"{item['name']}: {item['status']} {item.get('permalink') or item.get('error', '')}\n")
    if item["status"] == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()
