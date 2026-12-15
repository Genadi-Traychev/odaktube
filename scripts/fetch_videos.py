import html
import json
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_FILE = ROOT_DIR / "videos.json"
CHANNELS_FILE = ROOT_DIR / "scripts" / "channels.json"

CANONICAL_CATEGORIES = [
    "Siyaset/Gündem",
    "Kişisel Gelişim",
    "Spor",
    "Müzik",
    "Akademik & Mühendislik",
    "Kaynak Teknolojileri",
    "Sinema / Dizi",
    "Ekonomi / Finans",
    "Diğer",
]

CATEGORY_ALIAS_MAP = {
    "siyaset": "Siyaset/Gündem",
    "gündem": "Siyaset/Gündem",
    "siyaset / gündem": "Siyaset/Gündem",
    "siyaset/gündem": "Siyaset/Gündem",
    "kişisel gelişim": "Kişisel Gelişim",
    "spor": "Spor",
    "müzik": "Müzik",
    "akademik": "Akademik & Mühendislik",
    "mühendislik": "Akademik & Mühendislik",
    "akademik/optik": "Akademik & Mühendislik",
    "akademik & mühendislik": "Akademik & Mühendislik",
    "akademik ve mühendislik": "Akademik & Mühendislik",
    "kaynak": "Kaynak Teknolojileri",
    "kaynak teknolojileri": "Kaynak Teknolojileri",
    "sinema": "Sinema / Dizi",
    "dizi": "Sinema / Dizi",
    "sinema/dizi": "Sinema / Dizi",
    "sinema / dizi": "Sinema / Dizi",
    "ekonomi": "Ekonomi / Finans",
    "finans": "Ekonomi / Finans",
    "ekonomi/finans": "Ekonomi / Finans",
    "ekonomi / finans": "Ekonomi / Finans",
    "teknoloji": "Diğer",
    "teknoloji & bilim": "Diğer",
    "bulgarca": "Diğer",
    "diğer": "Diğer",
    "genel": "Diğer",
}

DEFAULT_CATEGORIES = list(CANONICAL_CATEGORIES)
DEFAULT_CHANNELS = [
    {"id": "UCYO_jab_esuFRV4b17AJtAw", "name": "3Blue1Brown", "category": "Akademik & Mühendislik"},
    {"id": "UCHnyfMqiRRG1u-2MsSQLbXA", "name": "Veritasium", "category": "Kişisel Gelişim"},
    {"id": "UC6107grRI4m0o2-emgoDnAA", "name": "SmarterEveryDay", "category": "Akademik & Mühendislik"},
    {"id": "UCSJ4gkVC6NrvII8umztf0Ow", "name": "Lofi Girl", "category": "Müzik"},
]

import threading
from collections import Counter

FETCH_STATS = Counter()
_STATS_LOCK = threading.Lock()


def note(key: str):
    with _STATS_LOCK:
        FETCH_STATS[key] += 1


SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
})


def clean_text(value: str) -> str:
    if not value:
        return ""
    return html.unescape(str(value)).strip()


def normalize_category_name(raw_cat: str) -> str:
    cleaned = clean_text(raw_cat)
    if not cleaned:
        return "Diğer"
    mapped = CATEGORY_ALIAS_MAP.get(cleaned.lower())
    if mapped:
        return mapped
    return cleaned if cleaned in CANONICAL_CATEGORIES else "Diğer"


def normalize_categories(_raw_categories=None) -> list[str]:
    # #9 Diğer sonrasını tamamen keser; yalnızca 9 sabit kategori döner.
    return list(CANONICAL_CATEGORIES)


def normalize_channels(raw_channels) -> list[dict]:
    if not isinstance(raw_channels, list):
        return list(DEFAULT_CHANNELS)
    normalized = []
    for ch in raw_channels:
        if not isinstance(ch, dict):
            continue
        ch_id = clean_text(ch.get("id") or "")
        if not ch_id:
            continue
        normalized.append({
            "id": ch_id,
            "name": clean_text(ch.get("name") or ch_id),
            "category": normalize_category_name(ch.get("category") or "Diğer"),
        })
    return normalized


def is_short(title: str, description: str, link: str) -> bool:
    url_l = (link or "").lower()
    title_l = (title or "").lower()
    desc_l = (description or "").lower()
    if "/shorts/" in url_l:
        return True
    if re.search(r"(?:^|\s)#shorts?\b", title_l) or re.search(r"(?:^|\s)#shorts?\b", desc_l):
        return True
    return False


def parse_firestore_value(val: dict):
    if "stringValue" in val:
        return val["stringValue"]
    if "booleanValue" in val:
        return val["booleanValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "arrayValue" in val:
        return [parse_firestore_value(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: parse_firestore_value(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def load_config_from_firestore():
    project_id = os.environ.get("FIRESTORE_PROJECT_ID", "").strip()
    uid = os.environ.get("FIRESTORE_USER_UID", "").strip()
    if not project_id or not uid:
        return None
    try:
        url = f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/(default)/documents/users/{uid}"
        resp = SESSION.get(url, timeout=15)
        if resp.status_code != 200:
            return None
        fields = resp.json().get("fields", {})
        channels = parse_firestore_value(fields["channels"]) if "channels" in fields else DEFAULT_CHANNELS
        if isinstance(channels, list) and len(channels) > 0:
            return {
                "categories": list(CANONICAL_CATEGORIES),
                "channels": normalize_channels(channels),
            }
    except Exception as exc:
        print(f"Firestore okuma uyarısı: {exc}")
    return None


def load_channels_config():
    fs_data = load_config_from_firestore()
    if fs_data:
        return fs_data["categories"], fs_data["channels"]

    if CHANNELS_FILE.exists():
        try:
            data = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
            chs = normalize_channels(data.get("channels") or DEFAULT_CHANNELS)
            if chs:
                return list(CANONICAL_CATEGORIES), chs
        except Exception as exc:
            print(f"channels.json okuma hatası: {exc}")

    return list(CANONICAL_CATEGORIES), list(DEFAULT_CHANNELS)


def fetch_channel_items(channel: dict, api_key: str = "") -> list[dict]:
    ch_id = (channel.get("id") or "").strip()
    ch_name = clean_text(channel.get("name") or ch_id)
    ch_cat = normalize_category_name(channel.get("category") or "Diğer")
    if not ch_id:
        return []

    if api_key and ch_id.startswith("UC"):
        try:
            uploads_id = "UU" + ch_id[2:]
            url = (
                "https://www.googleapis.com/youtube/v3/playlistItems"
                f"?part=snippet&playlistId={uploads_id}&maxResults=8&key={api_key}"
            )
            r = SESSION.get(url, timeout=12)
            note(f"API playlistItems HTTP {r.status_code}")
            if r.status_code == 200:
                items = r.json().get("items", [])
                out = []
                for it in items:
                    sn = it.get("snippet", {})
                    vid = (sn.get("resourceId") or {}).get("videoId", "")
                    if not vid:
                        continue
                    title = clean_text(sn.get("title") or "Başlıksız Video")
                    desc = clean_text(sn.get("description") or "")
                    link = f"https://www.youtube.com/watch?v={vid}"
                    pub = sn.get("publishedAt") or datetime.now(timezone.utc).isoformat()
                    out.append({
                        "id": vid,
                        "title": title,
                        "link": link,
                        "pubDate": pub,
                        "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                        "channelId": ch_id,
                        "channelName": ch_name,
                        "category": ch_cat,
                        "isLive": False,
                        "isShort": is_short(title, desc, link),
                    })
                if out:
                    return out
        except Exception:
            pass

    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch_id}"
    try:
        r = SESSION.get(rss_url, timeout=12)
        note(f"RSS HTTP {r.status_code}")
        if r.status_code != 200 or not r.text:
            return []
        root = ET.fromstring(r.text)
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
            "media": "http://search.yahoo.com/mrss/",
        }
        out = []
        for entry in root.findall("atom:entry", ns)[:8]:
            vid = (entry.findtext("yt:videoId", default="", namespaces=ns) or "").strip()
            title = clean_text(entry.findtext("atom:title", default="Başlıksız Video", namespaces=ns))
            pub = (entry.findtext("atom:published", default="", namespaces=ns) or datetime.now(timezone.utc).isoformat()).strip()
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href") if link_el is not None else "") or f"https://www.youtube.com/watch?v={vid}"
            desc = clean_text(entry.findtext("media:group/media:description", default="", namespaces=ns))
            if not vid:
                continue
            out.append({
                "id": vid,
                "title": title,
                "link": link,
                "pubDate": pub,
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                "channelId": ch_id,
                "channelName": ch_name,
                "category": ch_cat,
                "isLive": False,
                "isShort": is_short(title, desc, link),
            })
        return out
    except Exception:
        return []


def fetch_channel_live_via_page(channel: dict) -> list[dict]:
    ch_id = (channel.get("id") or "").strip()
    ch_name = clean_text(channel.get("name") or ch_id)
    ch_cat = normalize_category_name(channel.get("category") or "Diğer")
    if not ch_id.startswith("UC"):
        return []

    try:
        live_url = f"https://www.youtube.com/channel/{ch_id}/live"
        r = SESSION.get(live_url, timeout=12, allow_redirects=True)
        if r.status_code != 200 or not r.text:
            return []
        body = r.text
        if '"isLive":true' not in body and "BADGE_STYLE_TYPE_LIVE_NOW" not in body:
            return []

        vid_match = (
            re.search(r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"[^}]*"isLive"\s*:\s*true', body)
            or re.search(r'"isLive"\s*:\s*true[^}]*"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', body)
            or re.search(r'https://www\.youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})', body)
        )
        if not vid_match:
            return []

        vid = vid_match.group(1)
        title_match = re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', body)
        title = clean_text(title_match.group(1) if title_match else f"{ch_name} - Canlı Yayın")

        return [{
            "id": vid,
            "title": title,
            "link": f"https://www.youtube.com/watch?v={vid}",
            "pubDate": datetime.now(timezone.utc).isoformat(),
            "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
            "channelId": ch_id,
            "channelName": ch_name,
            "category": ch_cat,
            "isLive": True,
            "isShort": False,
        }]
    except Exception:
        return []


def fetch_video_details(video_ids: list[str], api_key: str) -> dict:
    """videos.list ile 50'şerli gruplar halinde canlı yayın durumunu sorgular.
    Her istek yalnızca 1 kota birimi harcar (search.list 100 birimdi)."""
    details = {}
    if not api_key or not video_ids:
        return details
    ids = list(dict.fromkeys(video_ids))
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        try:
            r = SESSION.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,liveStreamingDetails",
                    "id": ",".join(chunk),
                    "maxResults": 50,
                    "key": api_key,
                },
                timeout=15,
            )
            if r.status_code != 200:
                print(f"videos.list uyarısı: HTTP {r.status_code}")
                break
            for it in r.json().get("items", []):
                sn = it.get("snippet", {})
                lsd = it.get("liveStreamingDetails", {})
                details[it.get("id")] = {
                    "liveBroadcastContent": sn.get("liveBroadcastContent", "none"),
                    "title": clean_text(sn.get("title") or ""),
                    "actualStartTime": lsd.get("actualStartTime"),
                }
        except Exception as exc:
            print(f"videos.list hatası: {exc}")
            break
    return details


def load_previous_items_by_channel() -> dict:
    """Önceki videos.json'daki video ve shorts'ları kanala göre gruplar.
    Bir kanal bu çalışmada çekilemezse (kota, RSS engeli vb.) eski videoları korunur."""
    by_channel = {}
    try:
        old = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return by_channel
    for key, is_short_flag in (("videos", False), ("shorts", True)):
        for v in old.get(key, []) or []:
            ch = v.get("channelId")
            if ch and v.get("id"):
                by_channel.setdefault(ch, []).append({**v, "isLive": False, "isShort": is_short_flag})
    return by_channel


def load_previous_live_dates() -> dict:
    """Önceki videos.json'daki canlı yayınların pubDate değerleri.
    Sayfa taramasıyla bulunan yayınlarda başlangıç zamanı bilinmediği için
    her çalışmada değişmesin diye eski değer korunur."""
    try:
        old = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
        return {v["id"]: v["pubDate"] for v in old.get("live", []) if v.get("id") and v.get("pubDate")}
    except Exception:
        return {}


def content_unchanged(payload: dict) -> bool:
    try:
        old = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False
    strip = lambda d: {k: v for k, v in d.items() if k != "generatedAt"}
    return strip(old) == strip(payload)


def main():
    categories, channels = load_channels_config()
    api_key = os.environ.get("YT_API_KEY", "").strip()

    videos_map = {}
    shorts_map = {}
    live_map = {}

    previous_by_channel = load_previous_items_by_channel()
    failed_channels = []

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(fetch_channel_items, ch, api_key): ch for ch in channels}
        for fut in as_completed(futures):
            ch = futures[fut]
            try:
                items = fut.result()
            except Exception:
                items = []
            if not items:
                # Çekilemedi: boş liste yazmak yerine önceki videoları koru.
                failed_channels.append(ch.get("name") or ch.get("id"))
                items = previous_by_channel.get(ch.get("id"), [])
            for v in items:
                vid = v["id"]
                if v["isShort"]:
                    shorts_map[vid] = v
                    videos_map.pop(vid, None)
                else:
                    videos_map[vid] = v
                    shorts_map.pop(vid, None)

    # 1) API varsa: son yüklenen videoların canlı durumunu ucuza sorgula (~1 birim / 50 video).
    if api_key:
        details = fetch_video_details(list(videos_map) + list(shorts_map), api_key)
        for vid, d in details.items():
            if d["liveBroadcastContent"] != "live":
                continue
            src = videos_map.pop(vid, None) or shorts_map.pop(vid, None)
            if not src:
                continue
            live_map[vid] = {
                **src,
                "title": d["title"] or src["title"],
                "pubDate": d["actualStartTime"] or src["pubDate"],
                "isLive": True,
                "isShort": False,
            }

    # 2) Kotasız yedek: kanal /live sayfalarını tara. Uzun süredir açık yayınları
    #    (son yüklemeler arasında görünmeyen 7/24 yayınlar gibi) bu yakalar.
    prev_live_dates = load_previous_live_dates()
    with ThreadPoolExecutor(max_workers=8) as live_pool:
        live_futures = [live_pool.submit(fetch_channel_live_via_page, ch) for ch in channels]
        for fut in as_completed(live_futures):
            try:
                live_items = fut.result()
            except Exception:
                continue
            for lv in live_items:
                if lv["id"] in live_map:
                    continue
                if lv["id"] in prev_live_dates:
                    lv["pubDate"] = prev_live_dates[lv["id"]]
                live_map[lv["id"]] = lv
                videos_map.pop(lv["id"], None)
                shorts_map.pop(lv["id"], None)

    videos_sorted = sorted(videos_map.values(), key=lambda x: x.get("pubDate", ""), reverse=True)[:500]
    shorts_sorted = sorted(shorts_map.values(), key=lambda x: x.get("pubDate", ""), reverse=True)[:250]
    live_sorted = sorted(live_map.values(), key=lambda x: x.get("pubDate", ""), reverse=True)[:50]

    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "categories": categories,
        "live": live_sorted,
        "videos": videos_sorted,
        "shorts": shorts_sorted,
    }

    print("İstek durumları:", dict(FETCH_STATS))
    if failed_channels:
        print(f"Çekilemeyen {len(failed_channels)}/{len(channels)} kanal (önceki videoları korundu): "
              + ", ".join(failed_channels[:15]) + (" ..." if len(failed_channels) > 15 else ""))

    if content_unchanged(payload):
        print("İçerik değişmedi, videos.json yazılmadı.")
        return

    OUTPUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Kaydedildi: {len(live_sorted)} canlı, {len(videos_sorted)} video, {len(shorts_sorted)} shorts")


if __name__ == "__main__":
    main()
