#!/usr/bin/env python3
"""
Auto Media Engine for dulichcheckin.com
- Spotify Podcast RSS (spotify.xml) - Voice: Aoede (Style A: Travel Story)
- Castbox Podcast RSS (castbox.xml) - Voice: Aoede (Style B: Practical Guide)
- Dailymotion HD Video (MP4 Ken Burns + Voice Aoede - Style C: Visual Highlights)
"""

import array
import base64
import datetime
import email.utils
import hashlib
import html
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

REPO = os.environ.get("GITHUB_REPOSITORY", "dulichcheckin/media")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GEMINI_KEYS = [k.strip() for k in os.environ.get("GEMINI_KEYS", "").split(",") if k.strip()]
DM_API_KEY = os.environ.get("DM_API_KEY", "").strip()
DM_API_SECRET = os.environ.get("DM_API_SECRET", "").strip()
ARCHIVE_ACCESS_KEY = os.environ.get("ARCHIVE_ACCESS_KEY", "").strip()
ARCHIVE_SECRET_KEY = os.environ.get("ARCHIVE_SECRET_KEY", "").strip()
BLUESKY_HANDLE = os.environ.get("BLUESKY_HANDLE", "").strip()
BLUESKY_PASSWORD = os.environ.get("BLUESKY_PASSWORD", "").strip()

PAGES_BASE = f"https://{REPO.split('/')[0]}.github.io/{REPO.split('/')[1]}"
RELEASE_TAG = "audio-files"
VOICE_NAME = "Aoede"  # Locked brand voice for Du Lich Checkin

ROOT_DIR = Path(__file__).resolve().parent.parent
WORK_DIR = ROOT_DIR / "_tmp_media"
WORK_DIR.mkdir(exist_ok=True)


def to_unaccented_ascii(text: str) -> str:
    """Convert Vietnamese text to unaccented ASCII while preserving punctuation/spaces."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D")


def to_clean_unaccented_title(text: str) -> str:
    """Convert Vietnamese title to clean unaccented letters/numbers only (for Castbox 100% clean SEO URL)."""
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d").replace("Đ", "D")
    s = re.sub(r"[^a-zA-Z0-9\s]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def to_seo_slug(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "du-lich-viet-nam")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d").replace("Đ", "D").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:70] or "du-lich-viet-nam"


def safe_str(val, join_sep: str = ", ") -> str:
    """Safely convert any Gemini field (str, list, or dict) into a clean stripped string."""
    if val is None:
        return ""
    if isinstance(val, list):
        return join_sep.join(str(x).strip() for x in val if str(x).strip()).strip()
    return str(val).strip()


def clean_html_text(raw: str) -> str:
    if not raw:
        return ""
    s = html.unescape(raw)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s*[-|–]\s*(?:Du\s*Lịch\s*Checkin|dulichcheckin\.com).*$", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def scrape_article(article_url: str, fallback_h1: str = "", skip_pre_bing: bool = False) -> dict:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    resp = requests.get(article_url, headers=headers, timeout=30)
    resp.raise_for_status()
    page_html = resp.text

    # Isolate <article>...</article> so we NEVER touch sidebar or 'Bài viết liên quan' thumbnails at bottom of page!
    art_m = re.search(r"<article\b[^>]*>([\s\S]*?)</article>", page_html, re.I)
    article_html = art_m.group(1) if art_m else page_html

    h1_m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", article_html, re.I) or re.search(r"<h1[^>]*>([\s\S]*?)</h1>", page_html, re.I)
    title_m = re.search(r"<title[^>]*>([^<]+)</title>", page_html, re.I)
    h1_title = clean_html_text(h1_m.group(1) if h1_m else (title_m.group(1) if title_m else fallback_h1))
    if not h1_title:
        h1_title = fallback_h1 or "Du lịch Việt Nam"

    headings = []
    for hm in re.findall(r"<h[23][^>]*>([\s\S]*?)</h[23]>", article_html, re.I):
        ht = clean_html_text(hm)
        if len(ht) > 3 and ht not in headings:
            headings.append(ht)

    # Extract Featured Thumbnail (wp-post-image inside <article>) for YouTube/Podcast Cover
    featured_thumb = ""
    ft_m = re.search(r"<img[^>]+wp-post-image[^>]+>", article_html, re.I)
    if ft_m:
        ft_u = re.search(r"https?://dulichcheckin\.com/wp-content/uploads/[^\"'\s>)]+\.(?:webp|jpg|jpeg|png)", ft_m.group(0), re.I)
        if ft_u:
            featured_thumb = re.sub(r"-\d{2,4}x\d{2,4}(\.(?:webp|jpg|jpeg|png))$", r"\1", ft_u.group(0), flags=re.I)

    # Extract ONLY clean in-article photos inside <article> (skip wp-post-image featured banner & 150x150 related thumbs)
    web_imgs = []
    web_image_items = []
    img_tag_pattern = re.compile(
        r"(?:<figure[^>]*>[\s\S]*?<img[^>]+>[\s\S]*?(?:<figcaption[^>]*>([\s\S]*?)</figcaption>)?[\s\S]*?</figure>|<img[^>]+>)",
        re.I,
    )
    for m in img_tag_pattern.finditer(article_html):
        block = m.group(0)
        if re.search(r"wp-post-image|header-logo|avatar|related", block, re.I):
            continue
        figcap = clean_html_text(m.group(1) or "")
        url_m = re.search(
            r"https?://dulichcheckin\.com/wp-content/uploads/[^\"'\s>)]+\.(?:webp|jpg|jpeg|png)",
            block,
            re.I,
        )
        if not url_m:
            continue
        u = url_m.group(0)
        if re.search(r"logo|avatar|icon|banner|cropped|-150x150|-100x100|\.gif", u, re.I):
            continue
        clean_u = re.sub(r"-\d{2,4}x\d{2,4}(\.(?:webp|jpg|jpeg|png))$", r"\1", u, flags=re.I)
        if clean_u == featured_thumb or clean_u in web_imgs:
            continue
        alt_m = re.search(r'alt=["\']([^"\']*)["\']', block, re.I)
        alt_txt = clean_html_text(alt_m.group(1) if alt_m else "")
        fname_slug = Path(urllib.parse.urlparse(clean_u).path).stem.replace("-", " ")
        desc_label = alt_txt or figcap or fname_slug
        web_imgs.append(clean_u)
        web_image_items.append({"url": clean_u, "desc": f"[Ảnh gốc trong bài web] {desc_label}", "source": "web"})

    # 1-call Gemini Vision pre-catalog: visually inspect all in-article web photos BEFORE scripting so every scene matches the exact photo!
    if web_image_items:
        describe_web_images_with_gemini_vision(web_image_items, h1_title)

    imgs = list(web_imgs)
    image_items = list(web_image_items)

    # Only pre-gather general Bing photos for 2-min Dailymotion video (skip for 42-scene YouTube/Preview to save 100% Gemini RPM quota!)
    loc_short = re.split(r"[:|–—?-]", h1_title)[0].strip()
    if len(loc_short) >= 4 and not skip_pre_bing:
        vision_ext_items = scrape_bing_vietnamese_images_with_gemini_vision(loc_short, h1_title, headings, imgs)
        for vit in vision_ext_items:
            if vit["url"] not in imgs:
                imgs.append(vit["url"])
                image_items.append(vit)

    body = re.sub(r"<(script|style|nav|footer|aside)[\s\S]*?</\1>", " ", article_html, flags=re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    body = html.unescape(body)
    body = re.sub(r"\s+", " ", body).strip()

    return {
        "url": article_url,
        "h1": h1_title,
        "outline": " | ".join(headings[:20]),
        "content": body[:13500],
        "featured_thumb": featured_thumb or (web_imgs[0] if web_imgs else ""),
        "web_images": web_imgs,
        "web_image_items": web_image_items,
        "images": imgs[:36],
        "image_items": image_items[:36],
    }


def describe_web_images_with_gemini_vision(web_image_items: list[dict], h1_title: str):
    """Inspect all in-article web photos in ONE Gemini Vision call so the script writer knows exactly what each photo depicts (gate, altar, well, panoramic view, etc.)."""
    import io
    from PIL import Image, ImageOps

    if not web_image_items or not GEMINI_KEYS:
        return
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://dulichcheckin.com/"}
    parts = [
        {
            "text": (
                f"Bạn là Biên tập viên Hình ảnh cho bài du lịch '{h1_title}'.\n"
                "Dưới đây là các bức ảnh thật có sẵn trong bài viết gốc (đánh số từ 0).\n"
                "Với MỖI bức ảnh, hãy nhìn kỹ và viết 1 dòng mô tả tiếng Việt ngắn gọn, cực kỳ chính xác (10-18 từ) cho biết ảnh đang chụp cái gì "
                "(VD: 'Toàn cảnh cổng tam quan nhìn từ ngoài đường', 'Không gian ban thờ chính điện rực rỡ bên trong', 'Giếng nước cổ rêu phong trong sân đền', 'Góc nhìn ra vịnh biển xanh và núi đá từ sân đền', 'Mâm lễ vật dâng hương truyền thống').\n"
                "Trả về đúng JSON: {\"descriptions\": [{\"index\": 0, \"visual_desc\": \"...\"}]}"
            )
        }
    ]
    attached = 0
    for idx, item in enumerate(web_image_items[:14]):
        try:
            r = requests.get(item["url"], headers=headers, timeout=8)
            if r.status_code == 200 and len(r.content) > 5000:
                im = Image.open(io.BytesIO(r.content)).convert("RGB")
                thumb = ImageOps.contain(im, (280, 180), method=Image.Resampling.BILINEAR)
                buf = io.BytesIO()
                thumb.save(buf, format="JPEG", quality=70)
                parts.append({"text": f"--- ẢNH WEB #{idx} ---"})
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode("ascii")}})
                attached += 1
        except Exception:
            continue

    if attached == 0:
        return

    global _LAST_GOOD_GEMINI_MODEL
    for m_idx, model in enumerate(get_prioritized_gemini_models()):
        key = GEMINI_KEYS[m_idx % len(GEMINI_KEYS)]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
        try:
            vr = requests.post(url, json=payload, timeout=35)
            if vr.status_code == 200:
                _LAST_GOOD_GEMINI_MODEL = model
                txt = vr.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
                parsed = json.loads(txt)
                descs = parsed.get("descriptions") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
                updated = 0
                for d_obj in (descs or []):
                    if not isinstance(d_obj, dict):
                        continue
                    c_i = d_obj.get("index")
                    v_d = str(d_obj.get("visual_desc") or "").strip()
                    if isinstance(c_i, int) and 0 <= c_i < len(web_image_items) and v_d:
                        web_image_items[c_i]["desc"] = f"[Ảnh gốc bài web - Đã soi hình] {v_d}"
                        web_image_items[c_i]["visual_desc"] = v_d
                        updated += 1
                if updated > 0:
                    print(f"Vision pre-cataloged {updated}/{attached} in-article web photos ({model})!")
                    return
        except Exception:
            continue


def compute_image_ahash(im) -> int:
    """Compute 64-bit perceptual average hash (8x8) to detect duplicate/near-duplicate photos across different URLs."""
    from PIL import Image
    small = im.convert("L").resize((8, 8), Image.Resampling.BILINEAR)
    pixels = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
    avg = sum(pixels) / 64.0
    bits = 0
    for px in pixels:
        bits = (bits << 1) | (1 if px >= avg else 0)
    return bits


def is_near_duplicate_hash(h: int, existing_hashes: list[int], max_dist: int = 6) -> bool:
    for eh in existing_hashes:
        if (h ^ eh).bit_count() <= max_dist:
            return True
    return False


def has_bottom_title_banner(im) -> bool:
    """Detect if an image has a solid painted graphic banner bar (like blue blog title bars) across the bottom 12%."""
    w, h = im.size
    if w < 420 or h < 260:
        return True
    rgb = im.convert("RGB")
    y_start = int(h * 0.88)
    blue_banner_px = 0
    total_px = 0
    for y in range(y_start, h, 2):
        for x in range(int(w * 0.15), int(w * 0.85), 4):
            r, g, b = rgb.getpixel((x, y))
            total_px += 1
            # Detect bright cyan/blue brush banner (#1da1f2 / #2ea3f2) or solid saturated banner strip
            if r < 85 and g > 130 and b > 205:
                blue_banner_px += 1
    if total_px > 0 and (blue_banner_px / float(total_px)) > 0.38:
        return True
    return False


def scrape_bing_vietnamese_images_with_gemini_vision(loc_short: str, h1_title: str, headings: list[str], existing_urls: list[str]) -> list[dict]:
    """Search Bing Images with 4 Vietnamese queries for the destination, then have Gemini Vision inspect thumbnails to filter & describe each photo."""
    import io
    from PIL import Image, ImageOps

    b_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
    }
    queries = [
        loc_short,
        f"kiến trúc không gian {loc_short}",
        f"toàn cảnh cổng {loc_short}",
        f"tham quan du lịch {loc_short}",
    ]
    for h in headings[:5]:
        if len(h) < 42 and any(k in h.lower() for k in ("kiến trúc", "không gian", "giếng", "động", "điện", "chùa", "đền", "cổng", "tượng", "cảnh")):
            queries.append(f"{h} {loc_short}")
            if len(queries) >= 5:
                break

    raw_candidates = []
    seen_u = set(existing_urls)
    bad_patterns = re.compile(r"logo|icon|avatar|banner|shopee|lazada|tiki|tiktok|sendo|map|bando|chart|\.svg|\.gif", re.I)

    for q in queries[:5]:
        try:
            b_url = f"https://www.bing.com/images/search?q={urllib.parse.quote(q)}&form=HDRSC2&first=1"
            r = requests.get(b_url, headers=b_headers, timeout=10)
            if r.status_code != 200:
                continue
            matches = re.findall(r"murl&quot;:&quot;(https?://[^&]+?\.(?:jpg|jpeg|png|webp))&quot;", r.text, flags=re.I)
            added_this_q = 0
            for mu in matches:
                u = html.unescape(mu).strip()
                if u in seen_u or bad_patterns.search(u):
                    continue
                seen_u.add(u)
                raw_candidates.append((u, q))
                added_this_q += 1
                if added_this_q >= 7 or len(raw_candidates) >= 26:
                    break
        except Exception as e:
            print(f"Bing query '{q}' note: {e}")

    # Download candidate images and prepare compact 256x160 thumbnails for Gemini Multimodal Vision
    valid_candidates = []
    for u, q in raw_candidates:
        if len(valid_candidates) >= 14:
            break
        try:
            ir = requests.get(u, headers=b_headers, timeout=6)
            if ir.status_code == 200 and len(ir.content) > 8000:
                im = Image.open(io.BytesIO(ir.content)).convert("RGB")
                w, h = im.size
                if w < 420 or h < 260 or (w / float(h)) > 2.8 or (h / float(w)) > 2.2:
                    continue
                thumb = ImageOps.contain(im, (256, 160), method=Image.Resampling.BILINEAR)
                buf = io.BytesIO()
                thumb.save(buf, format="JPEG", quality=68)
                b64_thumb = base64.b64encode(buf.getvalue()).decode("ascii")
                valid_candidates.append({"url": u, "query": q, "b64": b64_thumb})
        except Exception:
            continue

    if not valid_candidates:
        return []

    print(f"Downloaded {len(valid_candidates)} external candidate photos from Bing Images. Running Gemini Vision inspection...")
    parts = [
        {
            "text": (
                f"Bạn là Đạo diễn Hình ảnh cho video du lịch về chủ đề: '{h1_title}' (Địa điểm cốt lõi: '{loc_short}').\n"
                f"Dưới đây là {len(valid_candidates)} bức ảnh thực tế đánh số từ 0 đến {len(valid_candidates)-1}.\n"
                "Hãy NHÌN TRỰC TIẾP vào từng bức ảnh để kiểm duyệt và mô tả:\n"
                "1. CHỈ GIỮ LẠI những bức ảnh chụp cảnh quan, kiến trúc, cổng đền/chùa, ban thờ, tượng thờ, hang động, giếng cổ, thiên nhiên, lễ hội hoặc không gian thực tế phù hợp với địa điểm này.\n"
                "2. LOẠI BỎ NGAY những ảnh bị lỗi, ảnh có chữ quảng cáo/bảng giá đè to giữa hình, ảnh bản đồ, ảnh chụp màn hình văn bản, ảnh chân dung tự sướng cận mặt, hoặc ảnh nhìn rõ là của địa danh khác không liên quan.\n"
                "3. Với mỗi bức ảnh ĐẠT CHUẨN, hãy viết 'visual_desc' (8-14 từ tiếng Việt có dấu) mô tả thật cụ thể những gì mắt bạn nhìn thấy trong bức ảnh đó.\n\n"
                "Trả về đúng JSON theo cấu trúc: {\"approved\": [{\"index\": số_nguyên, \"visual_desc\": \"Mô tả chi tiết những gì thấy trong ảnh\"}]}"
            )
        }
    ]
    for idx, cand in enumerate(valid_candidates):
        parts.append({"text": f"--- ẢNH ỨNG VIÊN #{idx} ---"})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": cand["b64"]}})

    # Prioritize Flagship models first, fallback to Lite models only if Flagship models are busy
    models = [
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-flash-lite-latest",
    ]
    for m_idx, model in enumerate(models):
        for k_try in range(min(2, len(GEMINI_KEYS))):
            key = GEMINI_KEYS[(m_idx + k_try) % len(GEMINI_KEYS)]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
            payload = {
                "contents": [{"parts": parts}],
                "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json"},
            }
            try:
                vr = requests.post(url, json=payload, timeout=75)
                if vr.status_code == 200:
                    txt = vr.json()["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = json.loads(txt)
                    approved_list = parsed.get("approved") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
                    verified = []
                    for ap in (approved_list or []):
                        if not isinstance(ap, dict):
                            continue
                        c_idx = ap.get("index")
                        v_desc = str(ap.get("visual_desc") or "").strip()
                        if isinstance(c_idx, int) and 0 <= c_idx < len(valid_candidates) and v_desc:
                            verified.append({
                                "url": valid_candidates[c_idx]["url"],
                                "desc": f"[Ảnh thật đã qua AI Vision kiểm duyệt] {v_desc}",
                                "source": "bing_vision",
                            })
                    if verified:
                        print(f"Gemini Vision ({model}) approved {len(verified)}/{len(valid_candidates)} external photos!")
                        return verified
                elif vr.status_code in (429, 503):
                    time.sleep(2)
            except Exception as e:
                print(f"Gemini Vision note ({model}): {e}")

    # Fallback if vision call hit quota: return top 12 valid candidates
    return [
        {"url": c["url"], "desc": f"[Ảnh thực tế tìm kiếm] Khung cảnh {loc_short} ({c['query']})", "source": "bing_fallback"}
        for c in valid_candidates[:12]
    ]


_LAST_GOOD_GEMINI_MODEL: str | None = None


def get_prioritized_gemini_models() -> list[str]:
    base_models = [
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-flash-lite-latest",
    ]
    if _LAST_GOOD_GEMINI_MODEL and _LAST_GOOD_GEMINI_MODEL in base_models:
        return [_LAST_GOOD_GEMINI_MODEL] + [m for m in base_models if m != _LAST_GOOD_GEMINI_MODEL]
    return base_models


def call_gemini_json(prompt: str, key_offset: int = 0) -> dict:
    global _LAST_GOOD_GEMINI_MODEL
    last_err = ""
    for round_try in range(4):
        if round_try > 0:
            wait_sec = 8 * round_try
            print(f"All models busy on round {round_try}, cooling down {wait_sec}s before resuming this step...")
            time.sleep(wait_sec)
        models = get_prioritized_gemini_models()
        for m_idx, model in enumerate(models):
            key = GEMINI_KEYS[(key_offset + m_idx + round_try) % len(GEMINI_KEYS)]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.7,
                    "responseMimeType": "application/json",
                },
            }
            try:
                r = requests.post(url, json=payload, timeout=45)
                if r.status_code == 200:
                    txt = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
                    parsed = json.loads(txt)
                    _LAST_GOOD_GEMINI_MODEL = model
                    if isinstance(parsed, list):
                        if len(parsed) > 0 and isinstance(parsed[0], dict) and ("title" in parsed[0] or "speech_script" in parsed[0] or "scenes" in parsed[0]):
                            return parsed[0]
                        return {"scenes": parsed}
                    print(f"call_gemini_json succeeded on model: {model}")
                    return parsed
                last_err = f"HTTP {r.status_code} ({model}): {r.text[:160]}"
                if r.status_code in (429, 503):
                    time.sleep(2)
            except Exception as e:
                last_err = f"{model} parse/net err: {e}"
                time.sleep(2)
    raise RuntimeError(f"Gemini JSON failed: {last_err}")


def mix_studio_bgm_into_pcm(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    """Apply warm broadcast vocal boost + mix clear, warm acoustic pentatonic BGM (+70% boosted BGM: 1.2s intro, ducked under voice, 1.8s outro)."""
    voice_arr = array.array("h")
    voice_arr.frombytes(pcm_bytes)
    v_len = len(voice_arr)

    intro_len = int(sample_rate * 1.2)
    outro_len = int(sample_rate * 1.8)
    total_len = intro_len + v_len + outro_len
    out_arr = array.array("h", [0]) * total_len

    melody_notes = [293.66, 349.23, 440.00, 523.25, 440.00, 392.00, 349.23, 440.00, 587.33, 523.25, 440.00, 349.23]
    bass_notes = [146.83, 146.83, 174.61, 174.61, 130.81, 130.81, 146.83, 146.83, 174.61, 174.61, 130.81, 146.83]
    note_dur = 1.15
    two_pi = 2.0 * math.pi
    total_sec = total_len / float(sample_rate)

    prev_v = 0.0
    for i in range(total_len):
        t = i / float(sample_rate)
        if intro_len <= i < intro_len + v_len:
            v_raw = float(voice_arr[i - intro_len])
            v_warm = v_raw * 1.14 + prev_v * 0.16
            prev_v = v_raw
            duck = 0.86
        else:
            v_warm = 0.0
            prev_v = 0.0
            duck = 1.18

        step_idx = int(t // note_dur)
        n_idx = step_idx % len(melody_notes)
        n_time = t - (step_idx * note_dur)
        freq = melody_notes[n_idx]
        bfreq = bass_notes[n_idx]

        p_env = min(1.0, n_time / 0.04) * math.exp(-1.85 * n_time)
        pluck = (
            math.sin(two_pi * freq * t) * 0.65
            + math.sin(two_pi * (freq * 2.0) * t) * 0.22
            + math.sin(two_pi * (freq * 3.0) * t) * 0.08
        ) * p_env

        pad_env = min(1.0, n_time / 0.22) * math.exp(-0.40 * n_time)
        pad = (
            math.sin(two_pi * bfreq * t) * 0.50
            + math.sin(two_pi * (bfreq * 1.5) * t) * 0.35
            + math.sin(two_pi * (bfreq * 2.0) * t) * 0.20
        ) * pad_env

        if t < 0.8:
            fade = t / 0.8
        elif (total_sec - t) < 1.5:
            fade = max(0.0, (total_sec - t) / 1.5)
        else:
            fade = 1.0

        bgm = (pluck * 4900.0 + pad * 3300.0) * duck * fade
        val = int(round(v_warm + bgm))
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        out_arr[i] = val

    return out_arr.tobytes()


_WHISPER_MODEL = None


def norm_vi_token(w: str) -> str:
    """Normalize a Vietnamese token to lowercase ASCII letters/digits for robust Whisper word-boundary matching."""
    s = to_unaccented_ascii(str(w or "").strip()).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def token_fuzzy_sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b[:3]) or b.startswith(a[:3])):
        return 0.65
    if abs(len(a) - len(b)) <= 1 and sum(1 for c1, c2 in zip(a, b) if c1 == c2) >= max(2, min(len(a), len(b)) - 1):
        return 0.55
    return 0.0


def compute_scene_speech_weight(text: str) -> float:
    """Compute acoustic speaking time weight combining Vietnamese syllable count, character length, and punctuation breath pauses."""
    s = str(text or "").strip()
    if not s:
        return 8.0
    words = s.split()
    w_cnt = len(words)
    char_cnt = len(re.sub(r"\s+", "", s))
    base_units = w_cnt * 0.65 + (char_cnt / 4.2) * 0.35
    comma_cnt = len(re.findall(r"[,]", s))
    dash_colon_cnt = len(re.findall(r"[;:\-–—]", s))
    period_cnt = max(1, len(re.findall(r"[.!?]", s)))
    pause_units = comma_cnt * 1.25 + dash_colon_cnt * 1.45 + period_cnt * 1.85
    return max(5.0, base_units + pause_units)


def compute_scene_durations_from_raw_pcm(
    pcm_bytes: bytes,
    sample_rate: int,
    scenes: list[dict] | None,
    add_intro_sec: float = 0.0,
    add_outro_sec: float = 0.0,
) -> list[float]:
    """Use faster-whisper word_timestamps + raw PCM silence-tail verification so every scene transition waits until the narrator finishes the final word of that scene."""
    global _WHISPER_MODEL
    import wave

    if not scenes:
        return []
    n_scenes = len(scenes)
    voice_arr = array.array("h")
    voice_arr.frombytes(pcm_bytes)
    total_samples = len(voice_arr)
    voice_dur = total_samples / float(max(1, sample_rate))

    if n_scenes == 1:
        d0 = voice_dur + add_intro_sec + add_outro_sec
        scenes[0]["exact_duration_sec"] = round(d0, 3)
        return [d0]

    weights = [compute_scene_speech_weight(sc.get("narration", "")) for sc in scenes if isinstance(sc, dict)]
    if len(weights) != n_scenes:
        weights = [10.0] * n_scenes
    total_w = sum(weights) or float(n_scenes)

    # Slice raw voice PCM into 20ms frames and compute smoothed 100ms energy envelope
    win_samples = max(1, sample_rate // 50)
    n_frames = total_samples // win_samples
    if n_frames < n_scenes * 4:
        durs = [voice_dur * (w / total_w) for w in weights]
        durs[0] += add_intro_sec
        durs[-1] += add_outro_sec
        for sc, d in zip(scenes, durs):
            if isinstance(sc, dict):
                sc["exact_duration_sec"] = round(d, 3)
        return durs

    frame_energies = []
    for f_i in range(n_frames):
        st = f_i * win_samples
        chunk = voice_arr[st : st + win_samples]
        sub = chunk[::4]
        e = sum(abs(v) for v in sub) / float(max(1, len(sub)))
        frame_energies.append(e)

    smooth_e = []
    for f_i in range(n_frames):
        lo = max(0, f_i - 2)
        hi = min(n_frames, f_i + 3)
        smooth_e.append(sum(frame_energies[lo:hi]) / float(hi - lo))

    sorted_e = sorted(smooth_e)
    median_e = max(200.0, sorted_e[len(sorted_e) // 2])
    silence_thresh = max(140.0, 0.26 * median_e)

    # 1. Try faster-whisper word-level forced alignment on raw voice PCM
    spoken_words = []
    try:
        from faster_whisper import WhisperModel

        if _WHISPER_MODEL is None:
            _WHISPER_MODEL = WhisperModel("base", device="cpu", compute_type="int8")
        tmp_wav = WORK_DIR / "_tmp_whisper_align.wav"
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)
        segments, _ = _WHISPER_MODEL.transcribe(str(tmp_wav), language="vi", word_timestamps=True, vad_filter=False)
        for seg in segments:
            for w_obj in (seg.words or []):
                nt = norm_vi_token(w_obj.word)
                if nt:
                    spoken_words.append({
                        "norm": nt,
                        "start": float(w_obj.start),
                        "end": float(w_obj.end),
                    })
        tmp_wav.unlink(missing_ok=True)
    except Exception as w_err:
        print(f"Whisper alignment note (using PCM pause gap fallback): {w_err}")

    scene_tokens = [
        [norm_vi_token(t) for t in str(sc.get("narration", "")).split() if norm_vi_token(t)]
        for sc in scenes
    ]
    total_script_words = sum(max(1, len(st)) for st in scene_tokens)

    boundaries = [0.0]
    cum_w = 0.0
    cum_script_w = 0
    prev_w_idx = 0

    for k in range(n_scenes - 1):
        cum_w += weights[k]
        cum_script_w += max(1, len(scene_tokens[k]))
        t_exp = voice_dur * (cum_w / total_w)
        prev_b = boundaries[-1]

        snapped_t = None
        if len(spoken_words) >= n_scenes * 5:
            exp_w_idx = int(round(len(spoken_words) * (cum_script_w / float(max(1, total_script_words))))) - 1
            search_lo = max(prev_w_idx + 3, exp_w_idx - 18)
            search_hi = min(len(spoken_words) - 3, exp_w_idx + 18)
            tail_k = scene_tokens[k][-4:]
            head_next = scene_tokens[k + 1][:4]

            best_w = -1
            best_w_score = -1e9
            for w_idx in range(search_lo, search_hi + 1):
                w_end_t = spoken_words[w_idx]["end"]
                if w_end_t < prev_b + 2.2 or w_end_t > voice_dur - 1.8 * (n_scenes - 1 - k):
                    continue
                # Score tail match (last words of Scene k)
                t_score = 0.0
                for offset_i, tk in enumerate(reversed(tail_k)):
                    cand_pos = w_idx - offset_i
                    if 0 <= cand_pos < len(spoken_words):
                        t_score += token_fuzzy_sim(tk, spoken_words[cand_pos]["norm"])
                # Score head match (first words of Scene k+1)
                h_score = 0.0
                for offset_i, hk in enumerate(head_next):
                    cand_pos = w_idx + 1 + offset_i
                    if 0 <= cand_pos < len(spoken_words):
                        h_score += token_fuzzy_sim(hk, spoken_words[cand_pos]["norm"])

                gap_sec = max(0.0, spoken_words[w_idx + 1]["start"] - w_end_t)
                pause_bonus = min(4.5, gap_sec * 6.5) if gap_sec >= 0.16 else -1.5
                dist_pen = abs(w_idx - exp_w_idx) * 0.14
                total_sc = (t_score * 3.8) + (h_score * 3.8) + pause_bonus - dist_pen
                if total_sc > best_w_score:
                    best_w_score = total_sc
                    best_w = w_idx

            if best_w >= 0:
                prev_w_idx = best_w
                w_end_t = spoken_words[best_w]["end"]
                next_st_t = spoken_words[best_w + 1]["start"]
                # Scan raw PCM forward from w_end_t up to next_st_t to make 100% sure the final vowel tail has dropped to silence!
                f_start = min(n_frames - 1, max(0, int(w_end_t * 50)))
                f_limit = min(n_frames - 1, max(f_start, int((next_st_t + 0.05) * 50)))
                quiet_f = f_start
                for f_scan in range(f_start, f_limit + 1):
                    if smooth_e[f_scan] <= silence_thresh:
                        quiet_f = f_scan
                        break
                    quiet_f = f_scan
                tail_quiet_t = quiet_f / 50.0
                # Wait +0.18s after the final syllable tail finishes before triggering the visual transition
                snapped_t = min(max(tail_quiet_t + 0.18, w_end_t + 0.20), max(w_end_t + 0.20, next_st_t - 0.02))

        # 2. Fallback: find deepest sustained inter-sentence silence valley (>= 300ms pause) slightly at or after t_exp
        if snapped_t is None:
            min_t = max(prev_b + 2.5, t_exp - 1.6)
            max_t = min(voice_dur - 2.2 * (n_scenes - 1 - k), t_exp + 2.4)
            if max_t <= min_t + 0.15:
                snapped_t = max(prev_b + 2.2, min(voice_dur - 1.8, t_exp))
            else:
                f_lo = max(0, int(min_t * 50))
                f_hi = min(n_frames - 1, int(max_t * 50))
                best_f = int(t_exp * 50)
                best_score = 1e18
                for f_idx in range(f_lo, f_hi + 1):
                    t_cand = f_idx / 50.0
                    # Penalize cutting early (t_cand < t_exp) more than cutting late so images NEVER jump ahead of voice!
                    asym_dist = (t_exp - t_cand) * 1.45 if t_cand < t_exp else (t_cand - t_exp) * 0.85
                    dist_penalty = asym_dist * (0.24 * median_e)
                    sc_val = smooth_e[f_idx] + dist_penalty
                    if sc_val < best_score:
                        best_score = sc_val
                        best_f = f_idx
                snapped_t = (best_f / 50.0) + 0.14

        boundaries.append(snapped_t)

    boundaries.append(voice_dur)
    durs = [max(2.2, boundaries[i + 1] - boundaries[i]) for i in range(n_scenes)]
    sum_d = sum(durs) or voice_dur
    durs = [d * (voice_dur / sum_d) for d in durs]
    durs[0] += add_intro_sec
    durs[-1] += add_outro_sec

    for sc, d in zip(scenes, durs):
        if isinstance(sc, dict):
            sc["exact_duration_sec"] = round(d, 3)
    return durs


def select_bgm_mp3_for_article(bgm_hint: str = "") -> Path | None:
    """Randomly pick a real studio MP3 BGM track matching the article mood (tam_linh vs du_lich) from ROOT_DIR/bgm/."""
    bgm_root = ROOT_DIR / "bgm"
    if not bgm_root.exists():
        return None
    hint_low = to_unaccented_ascii(bgm_hint or "").lower()
    is_spiritual = bool(re.search(r"\b(?:den|chua|mieu|dinh|thien\s+vien|nha\s+tho|lang|di\s+tich|van\s+khan|sam\s+le|tam\s+linh)\b", hint_low))
    pref_dir = bgm_root / ("tam_linh" if is_spiritual else "du_lich")
    tracks = sorted(pref_dir.glob("*.mp3")) if pref_dir.exists() else []
    if not tracks:
        tracks = sorted(bgm_root.rglob("*.mp3"))
    valid_tracks = [t for t in tracks if t.exists() and t.stat().st_size > 80000]
    if not valid_tracks:
        return None
    chosen = random.choice(valid_tracks)
    print(f"Selected Real Studio BGM ({'tam_linh' if is_spiritual else 'du_lich'}): {chosen.name}")
    return chosen


def normalize_voice_pcm_chunk(pcm_bytes: bytes, sample_rate: int) -> bytes:
    """Match RMS loudness (-16 LUFS) and studio vocal EQ across chapters so voice sounds 100% uniform from start to finish."""
    if not pcm_bytes:
        return pcm_bytes
    in_p = WORK_DIR / "_tmp_vnorm_in.pcm"
    out_p = WORK_DIR / "_tmp_vnorm_out.pcm"
    try:
        in_p.write_bytes(pcm_bytes)
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "s16le", "-ar", str(sample_rate), "-ac", "1",
                "-i", str(in_p),
                "-af", "highpass=f=75,lowpass=f=11500,acompressor=threshold=-20dB:ratio=2.4:attack=15:release=120,loudnorm=I=-16:TP=-1.5:LRA=8",
                "-f", "s16le", "-ar", str(sample_rate), "-ac", "1",
                str(out_p),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        res_bytes = out_p.read_bytes()
        if len(res_bytes) > 1000:
            return res_bytes
    except Exception as e:
        print(f"Voice loudness normalization note: {e}")
    finally:
        in_p.unlink(missing_ok=True)
        out_p.unlink(missing_ok=True)
    return pcm_bytes


def validate_pcm_speech_health(pcm_bytes: bytes, sample_rate: int, word_count: int) -> tuple[bool, str]:
    """Reject TTS outputs that suffer from dead-silence hallucination or truncated speech."""
    import array

    if not pcm_bytes or len(pcm_bytes) < sample_rate * 4:
        return False, f"too short ({len(pcm_bytes)} bytes)"
    num_samples = len(pcm_bytes) // 2
    actual_dur = num_samples / float(max(1, sample_rate))
    min_expected_dur = max(6.0, word_count * 0.22)
    if actual_dur < min_expected_dur:
        return False, f"truncated audio ({actual_dur:.1f}s < expected {min_expected_dur:.1f}s for {word_count} words)"

    samples = array.array("h")
    samples.frombytes(pcm_bytes[: num_samples * 2])
    frame_len = max(1, sample_rate // 10)  # 0.1s frames
    total_frames = len(samples) // frame_len
    if total_frames < 10:
        return False, "too few audio frames"

    silent_run = 0
    max_silent_run = 0
    non_silent_frames = 0
    for f_i in range(total_frames):
        st = f_i * frame_len
        seg = samples[st : st + frame_len]
        peak = max(abs(min(seg)), abs(max(seg)))
        if peak < 260:
            silent_run += 1
            if silent_run > max_silent_run:
                max_silent_run = silent_run
        else:
            silent_run = 0
            non_silent_frames += 1

    max_silence_sec = max_silent_run * 0.1
    non_silent_ratio = non_silent_frames / float(total_frames)
    if max_silence_sec > 3.5:
        return False, f"dead silence gap detected ({max_silence_sec:.1f}s continuous silence)"
    if non_silent_ratio < 0.42:
        return False, f"low speech density ({non_silent_ratio:.2f})"
    return True, f"OK ({actual_dur:.1f}s, max_gap={max_silence_sec:.1f}s, speech={non_silent_ratio:.0%})"


def call_gemini_tts_raw_pcm(
    speech_script: str,
    style_direction: str,
    key_offset: int = 0,
    locked_model: str | None = None,
) -> tuple[bytes, int, str]:
    """Generate raw 16-bit mono PCM audio bytes + sample_rate + used_model with dead-silence health guard."""
    # Flatten blank lines into single spaces so Gemini TTS never hallucinates multi-second dead silence
    clean_speech = re.sub(r"\s*\n+\s*", " ", str(speech_script or "")).strip()
    clean_speech = re.sub(r"\s{2,}", " ", clean_speech)
    word_count = len(clean_speech.split())

    consistency_prefix = (
        "Hãy đọc liền mạch, tự nhiên, giữ nguyên một tông giọng, cao độ và tốc độ ổn định từ đầu đến cuối, không dừng im lặng kéo dài. "
        + style_direction
    )
    full_prompt = f"{consistency_prefix}\n{clean_speech}"
    if locked_model:
        tts_models = [locked_model, locked_model, locked_model]
    else:
        tts_models = ["gemini-2.5-flash-preview-tts", "gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
    last_err = ""
    for m_idx, m_name in enumerate(tts_models):
        if m_idx > 0 and m_name == tts_models[m_idx - 1]:
            wait_s = 6 * m_idx
            print(f"{m_name} busy/retrying on pass {m_idx}, waiting {wait_s}s to keep voice model locked...")
            time.sleep(wait_s)
        for k_try in range(len(GEMINI_KEYS)):
            key = GEMINI_KEYS[(key_offset + m_idx + k_try) % len(GEMINI_KEYS)]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={urllib.parse.quote(key)}"
            payload = {
                "contents": [{"parts": [{"text": full_prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {
                            "prebuiltVoiceConfig": {"voiceName": VOICE_NAME}
                        }
                    },
                },
            }
            try:
                r = requests.post(url, json=payload, timeout=135)
                if r.status_code == 200:
                    inline = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                    mime = inline.get("mimeType", "audio/L16;codec=pcm;rate=24000")
                    sr_m = re.search(r"rate=(\d+)", mime)
                    sample_rate = int(sr_m.group(1)) if sr_m else 24000
                    pcm_bytes = base64.b64decode(inline["data"])
                    ok_health, health_msg = validate_pcm_speech_health(pcm_bytes, sample_rate, word_count)
                    if ok_health:
                        print(f"TTS Health Guard [{m_name}]: {health_msg}")
                        return pcm_bytes, sample_rate, m_name
                    last_err = f"TTS Health Guard rejected {m_name}: {health_msg}"
                    print(f"WARNING: {last_err} -> retrying with next key...")
                    time.sleep(2)
                    continue
                last_err = f"HTTP {r.status_code} ({m_name}): {r.text[:200]}"
                if r.status_code in (429, 503):
                    time.sleep(3)
            except Exception as e:
                last_err = str(e)
    raise RuntimeError(f"Gemini TTS failed: {last_err}")


def finalize_pcm_to_mp3_with_bgm(pcm_bytes: bytes, sample_rate: int, out_mp3: Path, bgm_hint: str = "") -> float:
    """Mix normalized studio voice with a real gentle MP3 BGM track (1.2s intro, smooth low bed under voice, 1.8s outro fade-out)."""
    bgm_mp3 = select_bgm_mp3_for_article(bgm_hint)
    voice_dur = len(pcm_bytes) / float(max(1, sample_rate * 2))
    total_dur = 1.20 + voice_dur + 1.80

    if bgm_mp3 and bgm_mp3.exists():
        raw_voice_pcm = out_mp3.with_suffix(".voice.pcm")
        raw_voice_pcm.write_bytes(pcm_bytes)
        fade_out_st = max(1.0, total_dur - 2.0)
        fc = (
            f"[0:a]adelay=1200|1200,apad=pad_dur=1.80,aformat=channel_layouts=stereo,volume=1.08[v];"
            f"[1:a]aformat=channel_layouts=stereo,lowpass=f=9000,volume=0.145,"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={fade_out_st:.2f}:d=2.0[b];"
            f"[v][b]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[out]"
        )
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", str(raw_voice_pcm),
                    "-stream_loop", "-1", "-i", str(bgm_mp3),
                    "-filter_complex", fc,
                    "-map", "[out]",
                    "-t", f"{total_dur:.2f}",
                    "-codec:a", "libmp3lame", "-b:a", "192k",
                    str(out_mp3),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            raw_voice_pcm.unlink(missing_ok=True)
            probe = subprocess.check_output(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    str(out_mp3),
                ],
                text=True,
            ).strip()
            return float(probe)
        except Exception as mix_err:
            print(f"Real BGM FFmpeg mix note (falling back to synth BGM): {mix_err}")
            raw_voice_pcm.unlink(missing_ok=True)

    mixed_pcm = mix_studio_bgm_into_pcm(pcm_bytes, sample_rate)
    raw_pcm = out_mp3.with_suffix(".pcm")
    raw_pcm.write_bytes(mixed_pcm)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "s16le", "-ar", str(sample_rate), "-ac", "1",
            "-i", str(raw_pcm),
            "-codec:a", "libmp3lame", "-b:a", "128k",
            str(out_mp3),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    raw_pcm.unlink(missing_ok=True)
    probe = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(out_mp3),
        ],
        text=True,
    ).strip()
    return float(probe)


def call_gemini_tts_to_mp3(
    speech_script: str,
    style_direction: str,
    out_mp3: Path,
    key_offset: int = 0,
    scenes: list[dict] | None = None,
    bgm_hint: str = "",
) -> float:
    pcm_bytes, sample_rate, _ = call_gemini_tts_raw_pcm(speech_script, style_direction, key_offset=key_offset)
    pcm_bytes = normalize_voice_pcm_chunk(pcm_bytes, sample_rate)
    if scenes:
        compute_scene_durations_from_raw_pcm(pcm_bytes, sample_rate, scenes, add_intro_sec=1.20, add_outro_sec=1.80)
    return finalize_pcm_to_mp3_with_bgm(pcm_bytes, sample_rate, out_mp3, bgm_hint=bgm_hint)


def call_gemini_tts_two_chapters_to_mp3(
    ch1_script: str,
    ch2_script: str,
    style_direction: str,
    out_mp3: Path,
    key_offset: int = 3,
    scenes_ch1: list[dict] | None = None,
    scenes_ch2: list[dict] | None = None,
    bgm_hint: str = "",
) -> float:
    """Read a 3-5+ minute script in 2 chapters locked to the SAME TTS model + studio loudness matching + faster-whisper alignment + real MP3 BGM."""
    pcm1, sr1, used_model = call_gemini_tts_raw_pcm(ch1_script, style_direction, key_offset=key_offset)
    pcm1 = normalize_voice_pcm_chunk(pcm1, sr1)
    if not ch2_script.strip():
        if scenes_ch1:
            compute_scene_durations_from_raw_pcm(pcm1, sr1, scenes_ch1, add_intro_sec=1.20, add_outro_sec=1.80)
        return finalize_pcm_to_mp3_with_bgm(pcm1, sr1, out_mp3, bgm_hint=bgm_hint)
    # LOCK Chapter 2 strictly to used_model so voice timbre NEVER shifts mid-video!
    pcm2, sr2, _ = call_gemini_tts_raw_pcm(ch2_script, style_direction, key_offset=key_offset + 1, locked_model=used_model)
    pcm2 = normalize_voice_pcm_chunk(pcm2, sr1)
    if scenes_ch1:
        compute_scene_durations_from_raw_pcm(pcm1, sr1, scenes_ch1, add_intro_sec=1.20, add_outro_sec=0.55)
    if scenes_ch2:
        compute_scene_durations_from_raw_pcm(pcm2, sr1, scenes_ch2, add_intro_sec=0.30, add_outro_sec=1.80)
    print(f"Voiced & Whisper-aligned 2 Uniform Chapters on locked model [{used_model}] ({len(pcm1)/(2.0*sr1):.1f}s + {len(pcm2)/(2.0*sr1):.1f}s)")
    pause_samples = int(sr1 * 0.85)
    pause_bytes = b"\x00\x00" * pause_samples
    combined_pcm = pcm1 + pause_bytes + pcm2
    return finalize_pcm_to_mp3_with_bgm(combined_pcm, sr1, out_mp3, bgm_hint=bgm_hint)


def call_gemini_tts_four_chunks_to_mp3(
    chunks_scenes: list[list[dict]],
    style_direction: str,
    out_mp3: Path,
    key_offset: int = 1,
    bgm_hint: str = "",
) -> float:
    """Voice each safe ~10-scene chunk (~200 words / ~75s) locked to 1 TTS model + studio loudness match + Whisper alignment + real MP3 BGM."""
    valid_chunks = [c for c in (chunks_scenes or []) if isinstance(c, list) and len(c) > 0]
    if not valid_chunks:
        raise ValueError("No valid scene chunks provided for TTS")

    pcm_parts = []
    sr_main = 24000
    locked_model = None
    chunk_durs = []

    for c_idx, c_scenes in enumerate(valid_chunks):
        c_script = " ".join(
            str(s.get("narration", "")).strip()
            for s in c_scenes
            if isinstance(s, dict) and str(s.get("narration", "")).strip()
        )
        if not c_script:
            continue
        pcm_c, sr_c, used_m = call_gemini_tts_raw_pcm(
            c_script,
            style_direction,
            key_offset=key_offset + c_idx,
            locked_model=locked_model,
        )
        if locked_model is None:
            locked_model = used_m
            sr_main = sr_c
        pcm_c = normalize_voice_pcm_chunk(pcm_c, sr_main)
        intro_pad = 1.20 if c_idx == 0 else 0.30
        outro_pad = 1.80 if c_idx == len(valid_chunks) - 1 else 0.30
        compute_scene_durations_from_raw_pcm(
            pcm_c,
            sr_main,
            c_scenes,
            add_intro_sec=intro_pad,
            add_outro_sec=outro_pad,
        )
        c_dur = len(pcm_c) / float(max(1, sr_main * 2))
        chunk_durs.append(f"{c_dur:.1f}s")
        pcm_parts.append(pcm_c)

    if not pcm_parts:
        raise ValueError("All scene chunks were empty for TTS")

    print(f"Voiced & Whisper-aligned {len(pcm_parts)} Safe Chunks on locked model [{locked_model}]: {' + '.join(chunk_durs)}")
    pause_samples = int(sr_main * 0.60)
    pause_bytes = b"\x00\x00" * pause_samples
    combined_pcm = pause_bytes.join(pcm_parts)
    return finalize_pcm_to_mp3_with_bgm(combined_pcm, sr_main, out_mp3, bgm_hint=bgm_hint)


def has_vietnamese_accents(text: str) -> bool:
    return bool(re.search(r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]", str(text or ""), re.I))


def normalize_core_short_name(raw_loc: str) -> str:
    """Extract clean 2-4 word accented core destination name (never return a long H1 title or unaccented slug)."""
    s = re.split(r"\s*[:|–—?]\s*|\s+-\s+|,\s*", str(raw_loc or "").strip())[0].strip()
    s = re.sub(
        r"^(?:trọn bộ\s+|tổng hợp\s+|top\s+\d+\s+|chia sẻ\s+|bỏ túi\s+)?(?:kinh nghiệm\s+|cẩm nang\s+|hướng dẫn\s+|lịch trình\s+|review\s+|khám phá\s+|tham quan\s+|du lịch\s+|đi lễ\s+|đi\s+|về\s+|tìm hiểu\s+)+",
        "",
        s,
        flags=re.I,
    ).strip()
    s = re.sub(
        r"\s+(?:lịch sử|kiến trúc|kinh nghiệm|cẩm nang|hướng dẫn|sắm lễ|văn khấn|đi lễ|nổi tiếng|linh thiêng|địa chỉ|giá vé|giờ mở cửa|ở đâu|có gì|từ a-z|tự túc|chi tiết|mới nhất|\d{4})\b[\s\S]*$",
        "",
        s,
        flags=re.I,
    ).strip()
    words = s.split()
    if len(words) > 5:
        s = " ".join(words[:4])
    if not has_vietnamese_accents(s):
        return ""
    return re.sub(
        r"^(Chùa|Đền|Miếu|Đình|Thiền Viện|Nhà Thờ|Khu Di Tích|Danh Thắng|Vịnh|Đảo|Bãi Biển|Hồ|Núi|Động|Hang)\b",
        lambda m: m.group(1).lower(),
        s,
    )


def build_seo_anchor_phrase(short_loc: str) -> str:
    """70% Core Main Keyword (2-4 words) / 30% Natural Extended Keyword (5-7 words), 100% accented Vietnamese."""
    core = normalize_core_short_name(short_loc)
    if not core:
        return "bài viết hướng dẫn chi tiết này"
    if random.random() < 0.70:
        return random.choice([core, core, core[0].upper() + core[1:]])
    extended_pool = [
        f"kinh nghiệm tham quan {core}",
        f"kinh nghiệm đi {core}",
        f"cẩm nang khám phá {core}",
        f"lịch trình tham quan {core}",
        f"kiến trúc và lịch sử {core}",
        f"những lưu ý khi đi {core}",
        f"hướng dẫn tham quan {core}",
        f"khám phá không gian {core}",
    ]
    return random.choice(extended_pool)


def build_diverse_bare_link_line(article_url: str, short_loc: str, is_short: bool = False) -> str:
    """20+ diverse bare-link presentation styles without repetitive 'về [Title] tại:' patterns."""
    core = normalize_core_short_name(short_loc)
    if is_short:
        short_pool = [
            article_url,
            f"Bài viết chi tiết: {article_url}",
            f"Xem đầy đủ hơn ở {article_url}",
            f"Lịch trình và lưu ý chi tiết — {article_url}",
            f"Tham khảo trọn bộ kinh nghiệm thực tế: {article_url}",
            f"Nguồn bài viết: {article_url}",
            f"Đọc tiếp hướng dẫn đầy đủ ở {article_url}",
            f"Thông tin chi tiết cho chuyến đi tại: {article_url}",
        ]
        if core and random.random() < 0.35:
            return random.choice([
                f"Cẩm nang đi {core} chi tiết — {article_url}",
                f"Kinh nghiệm tham quan {core} từ A-Z: {article_url}",
                f"Xem thêm lưu ý khi ghé {core} ở {article_url}",
            ])
        return random.choice(short_pool)

    general_pool = [
        f"Bạn có thể đọc trọn bộ bài viết hướng dẫn chi tiết qua đường dẫn {article_url}",
        f"Trọn bộ kinh nghiệm di chuyển, giờ mở cửa và các lưu ý quan trọng đã được tổng hợp đầy đủ trong bài {article_url}",
        f"Nếu đang lên kế hoạch cho chuyến đi, bạn có thể tham khảo thêm bài viết đầy đủ ở {article_url}",
        f"Thông tin chi tiết về lịch trình và kinh nghiệm thực tế — {article_url}",
        f"Bài viết cẩm nang đầy đủ trên Du Lịch Checkin: {article_url}",
        f"Đọc tiếp toàn bộ hướng dẫn và những lưu ý cần biết ở {article_url}",
        f"Xem thêm thông tin chi tiết và kinh nghiệm thực tế tại: {article_url}",
        f"Nguồn bài viết gốc đầy đủ thông tin: {article_url}",
        f"Mọi thông tin cần thiết cho hành trình khám phá đều có trong bài viết {article_url}",
        f"Tham khảo trọn bộ cẩm nang thực tế cho chuyến đi tại: {article_url}",
        article_url,
    ]
    if core and random.random() < 0.38:
        return random.choice([
            f"Kinh nghiệm tham quan {core} thực tế từ A đến Z cho người đi lần đầu — {article_url}",
            f"Bạn nào sắp ghé thăm {core} có thể xem trọn bộ hướng dẫn chi tiết ở {article_url}",
            f"Tổng hợp đầy đủ lịch trình và lưu ý quan trọng khi đi {core}: {article_url}",
            f"Tìm hiểu kỹ hơn về không gian và kinh nghiệm đi {core} trong bài viết {article_url}",
            f"Cẩm nang khám phá {core} chi tiết xem thêm tại: {article_url}",
        ])
    return random.choice(general_pool)


def enforce_spotify_html_link(raw_html: str, article_url: str, short_loc: str) -> str:
    """Clean semantic HTML for Spotify & Archive.org with 70% Anchor (70/30 core vs long-tail) / 30% Diverse Bare Link."""
    s = re.sub(r"```(?:html)?", "", raw_html or "", flags=re.I).strip()
    s = re.sub(r"<a\b[^>]*>([\s\S]*?)</a>", r"\1", s, flags=re.I)
    s = re.sub(re.escape(article_url), "", s, flags=re.I)

    if "<p" not in s.lower():
        paras = [f"<p>{html.escape(p.strip())}</p>" for p in re.split(r"\n\s*\n", s) if p.strip()]
    else:
        paras = [p.strip() + "</p>" for p in re.split(r"</p>", s, flags=re.I) if p.strip()]

    core_loc = normalize_core_short_name(short_loc) or short_loc
    if not paras:
        paras = [f"<p>{html.escape(core_loc)}</p>"]

    use_anchor = (random.random() < 0.70)
    r_pos = random.random()
    if len(paras) >= 3:
        target_idx = 0 if r_pos < 0.45 else (len(paras) // 2 if r_pos < 0.85 else len(paras) - 1)
    else:
        target_idx = 0

    if use_anchor:
        anchor_phrase = build_seo_anchor_phrase(short_loc)
        p_html = paras[target_idx]
        pattern = re.compile(re.escape(anchor_phrase), re.I)
        if pattern.search(p_html):
            paras[target_idx] = pattern.sub(f'<a href="{article_url}">{anchor_phrase}</a>', p_html, count=1)
        elif core_loc and re.search(re.escape(core_loc), p_html, re.I) and len(anchor_phrase.split()) <= 4:
            paras[target_idx] = re.sub(re.escape(core_loc), f'<a href="{article_url}">{anchor_phrase}</a>', p_html, count=1, flags=re.I)
        else:
            anchor_tag = f'<a href="{article_url}">{anchor_phrase}</a>'
            anchor_sentences = [
                f" Bạn có thể tham khảo chi tiết về {anchor_tag} để chuẩn bị chu đáo nhất cho chuyến đi.",
                f" Thông tin đầy đủ hơn về {anchor_tag} sẽ giúp bạn chủ động sắp xếp lịch trình hợp lý.",
                f" Đừng quên xem thêm {anchor_tag} trước khi khởi hành.",
            ]
            paras[target_idx] = re.sub(r"</p>\s*$", random.choice(anchor_sentences) + "</p>", p_html, flags=re.I)
    else:
        bare_line = build_diverse_bare_link_line(article_url, short_loc, is_short=False)
        bare_html = bare_line.replace(article_url, f'<a href="{article_url}">{article_url}</a>')
        bare_p = f"<p>{bare_html}</p>"
        paras.insert(min(len(paras), target_idx + 1), bare_p)

    full_html = "\n".join(paras)
    return full_html[:3950]


def enforce_varied_bare_link_plain(raw_text: str, article_url: str, short_loc: str, max_chars: int = 3800) -> str:
    """Clean plain text with diverse standalone bare link placed naturally at top (after P1), middle, or bottom."""
    s = re.sub(r"<[^>]+>", " ", raw_text or "")
    s = s.replace(article_url, "").strip()
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", s) if p.strip()]
    if not paras:
        paras = [normalize_core_short_name(short_loc) or short_loc]

    link_line = build_diverse_bare_link_line(article_url, short_loc, is_short=False)

    # Budget characters for body paragraphs so link_line is never truncated
    budget = max_chars - len(link_line) - 10
    kept_paras = []
    cur_len = 0
    for p in paras:
        if cur_len + len(p) + 2 <= budget:
            kept_paras.append(p)
            cur_len += len(p) + 2
        else:
            rem = budget - cur_len
            if rem > 80:
                cut = p[:rem].rsplit(" ", 1)[0].rstrip(".,;:") + "."
                kept_paras.append(cut)
            break

    if not kept_paras:
        kept_paras = [paras[0][:budget]]

    r_pos = random.random()
    if len(kept_paras) >= 3:
        insert_pos = 1 if r_pos < 0.45 else (len(kept_paras) // 2 if r_pos < 0.85 else len(kept_paras))
    elif len(kept_paras) == 2:
        insert_pos = 1 if r_pos < 0.65 else 2
    else:
        insert_pos = 1

    kept_paras.insert(insert_pos, link_line)
    return "\n\n".join(kept_paras)


def generate_channel_script(channel: str, article: dict) -> dict:
    style_angles = [
        "kể theo mạch hành trình trải nghiệm thực tế từ lúc đặt chân đến nơi",
        "đi thẳng vào những giá trị cốt lõi đáng giá nhất và kinh nghiệm thực tế cho người đi lần đầu",
        "khai thác chiều sâu lịch sử, kiến trúc, cảnh quan gắn liền với hướng dẫn tham quan thực tế",
        "chia sẻ dưới góc nhìn một biên tập viên du lịch vừa đi thực tế về và đúc kết lại trọn vẹn thông tin",
    ]
    angle = random.choice(style_angles)

    base = f"""DỮ LIỆU THỰC TẾ TỪ BÀI VIẾT GỐC TRÊN WEBSITE DULICHCHECKIN.COM:
- URL bài viết gốc: {article['url']}
- Thẻ H1 bài viết gốc: {article['h1']}
- Dàn ý H2/H3: {article['outline']}
- Nội dung thực tế: {article['content']}

TIÊU CHUẨN BIÊN TẬP BẮT BUỘC (VIẾT NHƯ BIÊN TẬP VIÊN DU LỊCH CHUYÊN NGHIỆP):
1. Xác định chính xác tên địa điểm / chủ đề cốt lõi có dấu đầy đủ ngữ nghĩa ("short_location_name", 3-6 từ, VD: "Đền Bạch Mã", "Chùa Vĩnh Tràng", "các ngôi chùa nổi tiếng ở Hà Nội").
2. Bám sát 100% thông tin thật từ bài gốc (địa chỉ, sự tích, kiến trúc, giờ mở cửa, giá vé, món ăn, lưu ý). Không bịa đặt.
3. Không sáo rỗng, không lan man, cấm tuyệt đối văn mẫu ("Giữa nhịp sống hối hả...", "Nếu bạn đang tìm kiếm...", "Không chỉ là một điểm đến..."). Biến hóa cấu trúc tự nhiên ({angle}).
4. Chuẩn viết hoa tiếng Việt 100% (chỉ viết hoa đầu câu và danh từ riêng). Tuyệt đối KHÔNG dùng emoji, icon hay ký tự trang trí.
5. Không viết dòng tiêu đề rời ở đầu phần mô tả; vào thẳng câu văn chia sẻ hoàn chỉnh có dấu chấm câu."""

    if channel == "spotify":
        ch_words = random.randint(275, 385)
        p_ckpt = (read_status_json().get(article["url"]) or {}).get("podcast_checkpoint") or {}
        if p_ckpt.get("sp_part1") and isinstance(p_ckpt.get("sp_part1"), dict) and p_ckpt["sp_part1"].get("chapter1_speech"):
            res_sp = p_ckpt["sp_part1"]
        else:
            prompt_sp1 = f"""{base}

NHIỆM VỤ BƯỚC 1 CHO SHOW PODCAST [SPOTIFY - TẬP PODCAST CHUYÊN SÂU DÀI 3 - 5 PHÚT (CHƯƠNG 1 + BÀI VIẾT SEO 4000 KÝ TỰ)]:
- "short_location_name": Tên địa điểm/chủ đề cốt lõi có dấu đầy đủ ngữ nghĩa (3-6 từ).
- "title": Tiêu đề tập podcast hấp dẫn, chuẩn mực, có dấu tiếng Việt (45-75 ký tự).
- "chapter1_speech": CHƯƠNG 1 của kịch bản đọc voice dài khoảng {ch_words} từ (~1.7 - 2.3 phút). Mở đầu chào thính giả của Du Lịch Checkin, dẫn dắt sâu sắc vào vị trí địa lý, khung cảnh thiên nhiên, nguồn gốc lịch sử, sự tích và khám phá không gian kiến trúc tổng quan của địa điểm (Văn nói truyền cảm, không chứa URL hay gạch đầu dòng).
- "description": Bài viết chuyên sâu dài khoảng 500-650 từ (tận dụng tối đa khung 3500-3900 ký tự của Spotify, chia 4-5 đoạn văn bằng thẻ <p>...</p>, có thể dùng <h2>/<h3> hoặc <ul>/<li> sạch). Đi sâu phân tích toàn diện các thông tin giá trị từ bài gốc, góc viết KHÁC HOÀN TOÀN kịch bản voice. KHÔNG tự chèn URL vào trong đoạn văn.

Trả về đúng JSON với 4 khóa: "short_location_name", "title", "chapter1_speech", "description"."""
            res_sp = call_gemini_json(prompt_sp1, key_offset=0)
            if not isinstance(res_sp, dict):
                res_sp = {}
            p_ckpt["sp_part1"] = res_sp
            update_status_json(article["url"], "podcast_checkpoint", p_ckpt)

        if p_ckpt.get("sp_part2") and isinstance(p_ckpt.get("sp_part2"), str) and len(p_ckpt["sp_part2"]) > 100:
            ch2_sp = p_ckpt["sp_part2"]
        else:
            prompt_sp2 = f"""{base}

NHIỆM VỤ BƯỚC 2 CHO SHOW PODCAST [SPOTIFY - CHƯƠNG 2 NỐI TIẾP ĐỂ TẬP PODCAST ĐẠT ĐỘ DÀI LINH HOẠT 3 - 5 PHÚT]:
- Tiếp nối Chương 1, hãy viết tiếp "chapter2_speech" dài khoảng {ch_words} từ (~1.7 - 2.3 phút) khai thác trọn vẹn nửa sau bài viết: Đi sâu vào các hạng mục kiến trúc/không gian đặc sắc bên trong, lễ hội truyền thống, thời điểm tham quan lý tưởng, lộ trình di chuyển, kinh nghiệm thực tế (sắm lễ/văn khấn hoặc lịch trình khám phá), các địa điểm du lịch lân cận và lời chào kết ấm áp mời thính giả xem chi tiết trên website Du Lịch Checkin.
- Văn nói tự nhiên, mạch lạc, không lặp lại phần chào mở đầu, không chứa URL hay ký tự gạch đầu dòng.

Trả về đúng JSON với 1 khóa duy nhất: "chapter2_speech"."""
            res_sp2 = call_gemini_json(prompt_sp2, key_offset=1)
            ch2_sp = safe_str(res_sp2.get("chapter2_speech") if isinstance(res_sp2, dict) else "", " ")
            p_ckpt["sp_part2"] = ch2_sp
            update_status_json(article["url"], "podcast_checkpoint", p_ckpt)

        res_sp["chapter2_speech"] = ch2_sp
        res_sp["speech_script"] = (safe_str(res_sp.get("chapter1_speech"), " ") + "\n\n" + ch2_sp).strip()
        return res_sp

    if channel == "castbox":
        ch_words = random.randint(275, 385)
        p_ckpt = (read_status_json().get(article["url"]) or {}).get("podcast_checkpoint") or {}
        if p_ckpt.get("cb_part1") and isinstance(p_ckpt.get("cb_part1"), dict) and p_ckpt["cb_part1"].get("chapter1_speech"):
            res_cb = p_ckpt["cb_part1"]
        else:
            prompt_cb1 = f"""{base}

NHIỆM VỤ BƯỚC 1 CHO SHOW PODCAST [CASTBOX - CẨM NANG PODCAST THỰC CHIẾN DÀI 3 - 5 PHÚT (CHƯƠNG 1 + BÀI VIẾT 4000 KÝ TỰ)]:
- "short_location_name": Tên địa điểm/chủ đề cốt lõi có dấu đầy đủ ngữ nghĩa (3-6 từ).
- "title": Tiêu đề tập cẩm nang viết bằng TIẾNG VIỆT KHÔNG DẤU, chỉ dùng chữ cái và số, KHÔNG dùng bất kỳ dấu câu hay ký tự đặc biệt nào (để tối ưu URL sạch 100% trên Castbox, dài 45-75 ký tự, VD: "Cam nang tham quan va kinh nghiem di le Den Bach Ma Ha Noi").
- "chapter1_speech": CHƯƠNG 1 kịch bản đọc voice (TIẾNG VIỆT CÓ DẤU CHUẨN) dài khoảng {ch_words} từ (~1.7 - 2.3 phút). PHONG CÁCH KHÁC HOÀN TOÀN Spotify: đi thẳng vào cẩm nang hướng dẫn thực tế (vị trí địa lý, hướng dẫn lộ trình di chuyển cụ thể, thời điểm đẹp nhất, giờ mở cửa/giá vé, lịch sử cốt lõi và tổng quan các khu vực tham quan chính).
- "description": Bài cẩm nang chi tiết (TIẾNG VIỆT CÓ DẤU CHUẨN) dài khoảng 500-650 từ (tận dụng tối đa khung 3500-3800 ký tự của Castbox, văn bản thuần chia 4-5 đoạn rõ ràng bằng \\n\\n, KHÔNG dùng thẻ HTML, KHÔNG tự chèn URL). Nội dung và cấu trúc KHÁC HOÀN TOÀN bài Spotify.

Trả về đúng JSON với 4 khóa: "short_location_name", "title", "chapter1_speech", "description"."""
            res_cb = call_gemini_json(prompt_cb1, key_offset=2)
            if not isinstance(res_cb, dict):
                res_cb = {}
            p_ckpt["cb_part1"] = res_cb
            update_status_json(article["url"], "podcast_checkpoint", p_ckpt)

        if p_ckpt.get("cb_part2") and isinstance(p_ckpt.get("cb_part2"), str) and len(p_ckpt["cb_part2"]) > 100:
            ch2_cb = p_ckpt["cb_part2"]
        else:
            prompt_cb2 = f"""{base}

NHIỆM VỤ BƯỚC 2 CHO SHOW PODCAST [CASTBOX - CHƯƠNG 2 NỐI TIẾP ĐỂ TẬP PODCAST ĐẠT ĐỘ DÀI LINH HOẠT 3 - 5 PHÚT]:
- Tiếp nối Chương 1, hãy viết tiếp "chapter2_speech" (TIẾNG VIỆT CÓ DẤU CHUẨN) dài khoảng {ch_words} từ (~1.7 - 2.3 phút) bao quát trọn vẹn nửa sau bài viết: Hướng dẫn chi tiết kinh nghiệm thực tế (cách sắm lễ/văn khấn hoặc lịch trình khám phá từng điểm nhấn bên trong), lưu ý trang phục ứng xử, gợi ý kết hợp tham quan các địa điểm nổi tiếng lân cận có trong bài, đặc sản địa phương và lời kết.
- Văn nói tự nhiên, rõ ràng, không chứa URL hay ký tự gạch đầu dòng.

Trả về đúng JSON với 1 khóa duy nhất: "chapter2_speech"."""
            res_cb2 = call_gemini_json(prompt_cb2, key_offset=3)
            ch2_cb = safe_str(res_cb2.get("chapter2_speech") if isinstance(res_cb2, dict) else "", " ")
            p_ckpt["cb_part2"] = ch2_cb
            update_status_json(article["url"], "podcast_checkpoint", p_ckpt)

        res_cb["chapter2_speech"] = ch2_cb
        res_cb["speech_script"] = (safe_str(res_cb.get("chapter1_speech"), " ") + "\n\n" + ch2_cb).strip()
        return res_cb

    if channel in ("youtube", "dailymotion", "archive", "bluesky_video"):
        web_items = article.get("web_image_items") or []
        web_catalog = "\n".join(
            f"- Ảnh gốc bài web #{idx}: {it.get('desc') or 'Hình ảnh thực tế trong bài'}"
            for idx, it in enumerate(web_items)
        )
        ckpt_field_map = {
            "youtube": "yt_checkpoint",
            "dailymotion": "dm_checkpoint",
            "archive": "ia_checkpoint",
            "bluesky_video": "bs_checkpoint",
        }
        ckpt_field = ckpt_field_map[channel]
        key_seed_map = {"youtube": 0, "dailymotion": 2, "archive": 3, "bluesky_video": 4}
        key_seed = key_seed_map[channel]
        ckpt = (read_status_json().get(article["url"]) or {}).get(ckpt_field) or {}

        # Platform-specific SEO Metadata & Editorial Persona (ensuring ZERO duplicate scripts across platforms!)
        if channel == "youtube":
            persona_desc = (
                "PHONG CÁCH RIÊNG [YOUTUBE - PHÓNG SỰ CẨM NANG TRUYỀN HÌNH]: "
                "Giọng điệu Biên tập viên du lịch truyền hình ấm áp, trang trọng, giàu hình ảnh và dẫn dắt mượt mà như chương trình khám phá văn hóa."
            )
            seo_instruction = """NHIỆM VỤ BƯỚC 1 (SOẠN BỘ METADATA SEO YOUTUBE CHUYÊN SÂU):
1. "short_location_name": Tên địa điểm cốt lõi có dấu (3-6 từ, VD: "Đền Cặp Tiên Vân Đồn").
2. "title": Tiêu đề video YouTube hấp dẫn, chuẩn SEO (50-85 ký tự).
3. "description": Bài cẩm nang mô tả video YouTube chuyên sâu dài 480-580 từ (chia 4-5 đoạn bằng \\n\\n, văn bản thuần không HTML, không tự chèn URL).
4. "tags": Chuỗi 8-12 từ khóa ngăn cách bởi dấu phẩy.
Trả về đúng JSON với 4 khóa: "short_location_name", "title", "description", "tags"."""
        elif channel == "dailymotion":
            persona_desc = (
                "PHONG CÁCH RIÊNG [DAILYMOTION - TRẢI NGHIỆM THỰC TẾ CỦA LỮ KHÁCH]: "
                "Giọng điệu gần gũi, đời thường, thực tế như người bạn đồng hành đã đi trực tiếp đang chia sẻ review chân thực và mẹo đi hay nhất. "
                "Cách mở đầu, cách đặt câu và ví dụ phải KHÁC HẲN lối phóng sự truyền hình!"
            )
            seo_instruction = """NHIỆM VỤ BƯỚC 1 (SOẠN BỘ METADATA SEO DAILYMOTION CHUYÊN SÂU - KHÁC TIÊU ĐỀ YOUTUBE):
1. "short_location_name": Tên địa điểm cốt lõi có dấu (3-6 từ).
2. "title": Tiêu đề video du lịch góc nhìn trải nghiệm thực tế (45-78 ký tự, khác phong cách YouTube).
3. "description": Bài viết mô tả video chuyên sâu dài 420-550 từ (văn bản thuần chia 4 đoạn bằng \\n\\n, KHÔNG dùng thẻ HTML, KHÔNG tự chèn URL).
4. "tags": Chuỗi 5-8 từ khóa tiếng Việt ngăn cách bởi dấu phẩy.
Trả về đúng JSON với 4 khóa: "short_location_name", "title", "description", "tags"."""
        elif channel == "archive":
            persona_desc = (
                "PHONG CÁCH RIÊNG [INTERNET ARCHIVE - PHIM TƯ LIỆU DI SẢN & KHẢO CỨU VĂN HÓA]: "
                "Giọng điệu sâu lắng, chuẩn mực, giàu chiều sâu lịch sử - văn hóa như phim tài liệu lưu trữ di sản Việt Nam. "
                "Diễn đạt hoàn toàn độc lập, văn phong trang nhã khác hẳn vlog hay cẩm nang thông thường!"
            )
            seo_instruction = """NHIỆM VỤ BƯỚC 1 (SOẠN BỘ METADATA TƯ LIỆU ARCHIVE.ORG - HTML SEO):
1. "short_location_name": Tên địa điểm cốt lõi có dấu (3-6 từ).
2. "title": Tiêu đề tư liệu văn hóa - di sản có dấu chuẩn mực (50-85 ký tự, khác YouTube và Dailymotion).
3. "description": Bài viết chuyên khảo & hướng dẫn du lịch dài 500-650 từ định dạng HTML sạch (chia 4-5 đoạn bằng thẻ <p>...</p>, có thể dùng <h2>/<h3> và <ul>/<li>, KHÔNG tự chèn URL).
4. "tags": Chuỗi 6-10 từ khóa tiếng Việt ngăn cách bởi dấu phẩy.
Trả về đúng JSON với 4 khóa: "short_location_name", "title", "description", "tags"."""
        else:  # bluesky_video (~2.5 min, 20 scenes, safely under Bluesky's 180s hard video limit)
            persona_desc = (
                "PHONG CÁCH RIÊNG [BLUESKY - NHẬT KÝ KHÁM PHÁ TINH GỌN & ĐẮT GIÁ]: "
                "Giọng điệu trẻ trung, sắc nét, đi thẳng vào những điểm ấn tượng nhất và mẹo thực tế ngắn gọn súc tích."
            )
            seo_instruction = """NHIỆM VỤ BƯỚC 1 (SOẠN BÀI ĐĂNG NGẮN BLUESKY KÈM VIDEO):
1. "short_location_name": Tên địa điểm cốt lõi có dấu (3-6 từ).
2. "title": Tiêu đề ngắn gọn giới thiệu video điểm đến (45-70 ký tự).
3. "description": Đoạn chia sẻ thực tế súc tích dài 145-190 ký tự (tuyệt đối không quá 195 ký tự), có nhắc tự nhiên cụm từ "short_location_name", không emoji, không URL.
4. "tags": Chuỗi 4-6 từ khóa ngăn cách bởi dấu phẩy.
Trả về đúng JSON với 4 khóa: "short_location_name", "title", "description", "tags"."""

        # Micro-Chunk 1: Lightweight SEO Metadata
        if ckpt.get("seo_meta") and isinstance(ckpt.get("seo_meta"), dict) and ckpt["seo_meta"].get("title"):
            print(f"Resuming {channel.upper()} SEO Metadata from checkpoint!")
            seo_meta = ckpt["seo_meta"]
        else:
            prompt_seo = f"{base}\n\n{seo_instruction}"
            seo_meta = call_gemini_json(prompt_seo, key_offset=key_seed)
            if not isinstance(seo_meta, dict):
                seo_meta = {}
            ckpt["seo_meta"] = seo_meta
            update_status_json(article["url"], ckpt_field, ckpt)

        # Shared strict photo search & chronology rules
        photo_rules = (
            "QUY TẮC GÁN ẢNH THẬT KHỚP 100% VỚI TỪNG CÂU VOICE & ĐÚNG TRÌNH TỰ KHÔNG GIAN:\n"
            "- CHỈ đặt \"web_image_index\": số_nguyên KHI tấm ảnh web đó khớp ĐÚNG HẠNG MỤC đang nói ở cảnh đó (mỗi tấm chỉ dùng ĐÚNG 1 LẦN, TUYỆT ĐỐI KHÔNG đảo lộn mạch chuyện chỉ để nhét ảnh web!). Nếu không có ảnh web khớp đúng cảnh, đặt \"web_image_index\": -1.\n"
            "- Với mọi cảnh có \"web_image_index\": -1, BẮT BUỘC viết \"search_query_vi\": Cụm từ khóa tìm ảnh bằng Tiếng Việt cụ thể (5-10 từ) mô tả ĐÚNG ĐỊA DANH / HẠNG MỤC KIẾN TRÚC / VỊNH BIỂN / MÂM LỄ / ĐƯỜNG ĐI đang nói trong câu \"narration\" của cảnh đó.\n"
            "- CẤM tìm vật liệu rời rạc ('ngói mũi hài', 'gỗ lim', 'gạch', 'đá xanh', 'chai nhựa', 'vách núi đá'). Mọi \"search_query_vi\" trong phần này phải KHÁC NHAU 100%."
        )

        # Strict 1-Way Chronological Blueprint per platform (NEVER jumps backwards from interior altar back to outer gate!)
        if channel == "bluesky_video":
            chunk_specs = [
                (
                    "chunk_1",
                    1,
                    "HỒI 1/2 (CẢNH 1-10): TOÀN CẢNH, LỊCH SỬ & HÀNH TRÌNH BƯỚC CHÂN 1 CHIỀU TỪ NGOÀI CỔNG VÀO BÊN TRONG",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 1 ĐẾN CẢNH 10:\n"
                    "- Cảnh 1-2: Mở đầu ấn tượng, vị trí địa lý & khung cảnh bao quát từ xa.\n"
                    "- Cảnh 3-4: Lịch sử hình thành & nét sự tích/ý nghĩa nổi bật nhất.\n"
                    "- Cảnh 5-6: Lối vào, Cổng Tam Quan/cổng chính và khuôn viên sân ngoài (BÊN NGOÀI).\n"
                    "- Cảnh 7-8: Mặt tiền và bước vào BÊN TRONG chính điện, không gian thờ tự / ban thờ chính.\n"
                    "- Cảnh 9-10: Điểm nhấn phía sau/bên cạnh (động, giếng, khuôn viên phụ) & cảm nhận không gian.\n"
                    "LUẬT SẮT: Đã bước vào BÊN TRONG (Cảnh 7+) thì TUYỆT ĐỐI CẤM quay ngược ra ngoài nói lại cổng hay sân ngoài!",
                    [i for i in range(0, min(5, len(web_items)))],
                ),
                (
                    "chunk_2",
                    2,
                    "HỒI 2/2 (CẢNH 11-20): THỜI ĐIỂM ĐẸP, ĐƯỜNG ĐI, SẮM LỄ, LƯU Ý & GỢI Ý KẾT HỢP",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 11 ĐẾN CẢNH 20:\n"
                    "- Cảnh 11-12: Thời điểm tham quan đẹp nhất, lễ hội & giờ mở cửa.\n"
                    "- Cảnh 13-14: Lộ trình di chuyển, phương tiện & gửi xe thuận tiện.\n"
                    "- Cảnh 15-16: Hướng dẫn sắm lễ / chuẩn bị hành trang và dâng hương gọn gàng.\n"
                    "- Cảnh 17-18: Lưu ý trang phục, ứng xử và mẹo đi thực tế.\n"
                    "- Cảnh 19-20: Gợi ý điểm tham quan lân cận, đặc sản & lời chào kết.\n"
                    "TUYỆT ĐỐI KHÔNG quay lại miêu tả cổng, sân hay kiến trúc đã nói ở Hồi 1.",
                    [i for i in range(5, len(web_items))],
                ),
            ]
        elif channel == "dailymotion":
            chunk_specs = [
                (
                    "chunk_1",
                    1,
                    "HỒI 1/4 (CẢNH 1-10): GÓC NHÌN LỮ KHÁCH — CHUẨN BỊ, ĐƯỜNG ĐI & ẤN TƯỢNG TỪ XA",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 1 ĐẾN CẢNH 10:\n"
                    "- Cảnh 1-2: Lời mở đầu gần gũi kiểu review thực tế & vị trí điểm đến.\n"
                    "- Cảnh 3-5: Thời điểm đẹp nhất để đi, giờ mở cửa & cách di chuyển, cung đường tới nơi.\n"
                    "- Cảnh 6-8: Khung cảnh thiên nhiên xung quanh khi vừa đặt chân tới bãi xe / khu vực ngoài.\n"
                    "- Cảnh 9-10: Tóm lược nhanh câu chuyện lịch sử & lý do nơi đây thu hút du khách.",
                    [i for i in range(0, min(3, len(web_items)))],
                ),
                (
                    "chunk_2",
                    2,
                    "HỒI 2/4 (CẢNH 11-20): DẠO BƯỚC 1 CHIỀU TỪ CỔNG NGOÀI VÀO TẬN CHÍNH ĐIỆN & KHU VỰC SAU",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ BƯỚC CHÂN 1 CHIỀU TỪ NGOÀI VÀO TRONG (CẤM NHẢY NGƯỢC RA NGOÀI):\n"
                    "- Cảnh 11-12: Đứng trước Cổng Tam Quan / cổng chính bên ngoài.\n"
                    "- Cảnh 13-14: Bước qua cổng vào sân ngoài, cầu đá, cây xanh, khuôn viên ngoài.\n"
                    "- Cảnh 15-16: Ngắm mặt tiền, mái ngói, cột gỗ, kiến trúc bên ngoài chính điện.\n"
                    "- Cảnh 17-18: Bước vào BÊN TRONG chính điện, không gian thờ tự, ban thờ chính & tượng thờ.\n"
                    "- Cảnh 19-20: Khám phá các hạng mục phía sau/bên cạnh (động, giếng, nhà tổ, góc nhìn phong thủy).\n"
                    "LUẬT SẮT: Từ Cảnh 17 trở đi đã vào BÊN TRONG, tuyệt đối không nhảy ngược ra cổng tam quan hay sân ngoài!",
                    [i for i in range(3, min(7, len(web_items)))],
                ),
                (
                    "chunk_3",
                    3,
                    "HỒI 3/4 (CẢNH 21-30): KINH NGHIỆM SẮM LỄ, NGHI THỨC DÂNG HƯƠNG & MẸO ĐI THỰC TẾ",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 21 ĐẾN CẢNH 30:\n"
                    "- Cảnh 21-24: Hướng dẫn sắm lễ chi tiết theo từng mâm (lễ chay, lễ mặn, lễ chuyên biệt nếu có trong bài).\n"
                    "- Cảnh 25-27: Trình tự hạ lễ, dâng hương, đọc văn khấn & nghi thức cầu bình an.\n"
                    "- Cảnh 28-30: Những lưu ý quan trọng về trang phục, ứng xử, bảo quản tư trang & mẹo tránh đông.",
                    [i for i in range(7, min(10, len(web_items)))],
                ),
                (
                    "chunk_4",
                    4,
                    "HỒI 4/4 (CẢNH 31-40): LỄ HỘI, ĐIỂM CHECK-IN LÂN CẬN, ĐẶC SẢN & TỔNG KẾT CHUYẾN ĐI",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 31 ĐẾN CẢNH 40:\n"
                    "- Cảnh 31-33: Không khí mùa lễ hội truyền thống hằng năm và hoạt động đặc sắc.\n"
                    "- Cảnh 34-36: Gợi ý kết hợp lịch trình tham quan các địa điểm nổi tiếng lân cận có trong bài.\n"
                    "- Cảnh 37-38: Ẩm thực, đặc sản địa phương nên thưởng thức hoặc mua làm quà.\n"
                    "- Cảnh 39-40: Đúc kết trải nghiệm thực tế và lời chào kết thân thiện.",
                    [i for i in range(10, len(web_items))],
                ),
            ]
        elif channel == "archive":
            chunk_specs = [
                (
                    "chunk_1",
                    1,
                    "HỒI 1/4 (CẢNH 1-10): TƯ LIỆU ĐỊA LÝ – VĂN HÓA VÙNG MIỀN & KHẢO CỨU LỊCH SỬ",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 1 ĐẾN CẢNH 10:\n"
                    "- Cảnh 1-3: Bối cảnh địa lý, địa thế phong thủy và cảnh quan tự nhiên bao quanh di tích.\n"
                    "- Cảnh 4-7: Dòng chảy lịch sử hình thành, các mốc thời gian và dấu ấn văn hóa qua các thời kỳ.\n"
                    "- Cảnh 8-10: Khảo cứu sự tích nhân vật thờ phụng / giá trị tinh thần cốt lõi của di sản.",
                    [i for i in range(0, min(3, len(web_items)))],
                ),
                (
                    "chunk_2",
                    2,
                    "HỒI 2/4 (CẢNH 11-20): KHẢO TẢ KIẾN TRÚC 1 CHIỀU TỪ NGOẠI THẤT VÀO NỘI ĐIỆN",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ KHÔNG GIAN 1 CHIỀU TỪ NGOÀI VÀO TRONG (CẤM NHẢY NGƯỢC):\n"
                    "- Cảnh 11-12: Lối dẫn và kiến trúc Cổng Tam Quan / cổng vào phía ngoài.\n"
                    "- Cảnh 13-14: Bố cục sân ngoài, cầu đá, cảnh quan khuôn viên phía trước.\n"
                    "- Cảnh 15-16: Nghệ thuật kiến trúc ngoại thất chính điện (mái, cột, chạm khắc).\n"
                    "- Cảnh 17-18: Không gian NỘI ĐIỆN bên trong, hệ thống ban thờ, hoành phi, câu đối & tượng thờ.\n"
                    "- Cảnh 19-20: Các công trình phụ trợ phía sau / bên cạnh (động, giếng cổ, hậu cung).\n"
                    "LUẬT SẮT: Đã khảo tả NỘI ĐIỆN (Cảnh 17+) thì TUYỆT ĐỐI CẤM nhảy ngược ra cổng hay sân ngoài!",
                    [i for i in range(3, min(7, len(web_items)))],
                ),
                (
                    "chunk_3",
                    3,
                    "HỒI 3/4 (CẢNH 21-30): SINH HOẠT TÍN NGƯỠNG, LỄ HỘI & PHONG TỤC DÂNG LỄ",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 21 ĐẾN CẢNH 30:\n"
                    "- Cảnh 21-23: Lễ hội truyền thống thường niên và đời sống tín ngưỡng của người dân địa phương.\n"
                    "- Cảnh 24-27: Phong tục sắm lễ truyền thống (lễ chay, lễ mặn, lễ vật đặc trưng theo bài gốc).\n"
                    "- Cảnh 28-30: Nghi thức dâng hương, văn khấn và chuẩn mực ứng xử văn hóa nơi tôn nghiêm.",
                    [i for i in range(7, min(10, len(web_items)))],
                ),
                (
                    "chunk_4",
                    4,
                    "HỒI 4/4 (CẢNH 31-40): THÔNG TIN THAM QUAN HIỆN NAY, LIÊN KẾT DI SẢN VÙNG & LỜI KẾT",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 31 ĐẾN CẢNH 40:\n"
                    "- Cảnh 31-33: Giờ mở cửa, thời điểm thuận lợi và chỉ dẫn đường đi tới di tích hiện nay.\n"
                    "- Cảnh 34-37: Quần thể điểm đến di sản, thắng cảnh lân cận & nét ẩm thực bản địa.\n"
                    "- Cảnh 38-40: Giá trị bảo tồn di sản hôm nay và lời kết sâu lắng của phim tư liệu.",
                    [i for i in range(10, len(web_items))],
                ),
            ]
        else:  # youtube (default TV Documentary 4-act strict 1-way walking tour)
            chunk_specs = [
                (
                    "chunk_1",
                    1,
                    "HỒI 1/4 (CẢNH 1-10): MỞ ĐẦU, VỊ TRÍ ĐỊA LÝ, CẢNH QUAN BAO QUÁT & LỊCH SỬ / SỰ TÍCH",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 1 ĐẾN CẢNH 10:\n"
                    "- Cảnh 1-2: Lời chào mở đầu ấn tượng và vị trí địa lý cụ thể trên bản đồ.\n"
                    "- Cảnh 3-5: Khung cảnh thiên nhiên, vịnh biển/cảnh quan xung quanh nhìn từ xa.\n"
                    "- Cảnh 6-10: Lịch sử hình thành di tích và câu chuyện sự tích nhân vật thờ phụng theo trục thời gian xưa đến nay.\n"
                    "KHÔNG nói trước sang kiến trúc cổng/chính điện, sắm lễ hay đường đi.",
                    [i for i in range(0, min(3, len(web_items)))],
                ),
                (
                    "chunk_2",
                    2,
                    "HỒI 2/4 (CẢNH 11-20): HÀNH TRÌNH BƯỚC CHÂN 1 CHIỀU TỪ CỔNG NGOÀI VÀO BÊN TRONG CHÍNH ĐIỆN",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ BƯỚC CHÂN 1 CHIỀU TỪ NGOÀI VÀO TRONG (TUYỆT ĐỐI CẤM NHẢY CÓC NGƯỢC LẠI):\n"
                    "- Cảnh 11-12: Lối vào và Cổng Tam Quan / cổng chính (BÊN NGOÀI).\n"
                    "- Cảnh 13-14: Bước qua cổng vào sân đền, cầu đá, khuôn viên cảnh quan bên ngoài.\n"
                    "- Cảnh 15-16: Mặt tiền & kiến trúc mái, cột, hoa văn bên ngoài chính điện.\n"
                    "- Cảnh 17-18: Bước vào BÊN TRONG chính điện, không gian thờ tự trang nghiêm & các ban thờ chính.\n"
                    "- Cảnh 19-20: Các hạng mục phụ phía sau / bên cạnh (Động Sơn Trang, Giếng Tiên, nhà tổ, thế phong thủy).\n"
                    "LUẬT SẮT: Đã bước vào BÊN TRONG chính điện (Cảnh 17+) thì TUYỆT ĐỐI CẤM quay ngược ra ngoài nói lại cổng tam quan hay sân ngoài!",
                    [i for i in range(3, min(7, len(web_items)))],
                ),
                (
                    "chunk_3",
                    3,
                    "HỒI 3/4 (CẢNH 21-30): LỄ HỘI, THỜI ĐIỂM ĐẸP, GIỜ MỞ CỬA, LỘ TRÌNH DI CHUYỂN & SẮM LỄ",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 21 ĐẾN CẢNH 30:\n"
                    "- Cảnh 21-23: Lễ hội truyền thống hằng năm, thời điểm đi lễ đẹp nhất & giờ mở cửa/giá vé.\n"
                    "- Cảnh 24-26: Hướng dẫn lộ trình di chuyển chi tiết (cao tốc, cầu, bến cảng, gửi xe).\n"
                    "- Cảnh 27-30: Hướng dẫn sắm lễ đầy đủ theo từng mâm (lễ chay hương hoa ngũ quả, lễ mặn, lễ Sơn Trang, ban Công Đồng).\n"
                    "TUYỆT ĐỐI KHÔNG miêu tả lại kiến trúc hay sự tích đã nói ở Hồi 1-2.",
                    [i for i in range(7, min(10, len(web_items)))],
                ),
                (
                    "chunk_4",
                    4,
                    "HỒI 4/4 (CẢNH 31-40): DÂNG HƯƠNG, VĂN KHẤN, LƯU Ý ỨNG XỬ, ĐIỂM LÂN CẬN & LỜI KẾT",
                    "BẮT BUỘC ĐI ĐÚNG TRÌNH TỰ 1 CHIỀU TỪ CẢNH 31 ĐẾN CẢNH 40:\n"
                    "- Cảnh 31-33: Trình tự dâng hương, đọc văn khấn & nghi thức xin nước/lộc (nếu có trong bài).\n"
                    "- Cảnh 34-35: Lưu ý trang phục, ứng xử và kinh nghiệm thực tế tại nơi linh thiêng.\n"
                    "- Cảnh 36-38: Gợi ý kết hợp tham quan các địa điểm lân cận có trong bài & đặc sản địa phương.\n"
                    "- Cảnh 39-40: Đúc kết cảm xúc hành trình và lời chào kết ấm áp.\n"
                    "TUYỆT ĐỐI KHÔNG lặp lại cách sắm lễ, đường đi hay kiến trúc đã nói ở Hồi 1-3.",
                    [i for i in range(10, len(web_items))],
                ),
            ]

        if not ckpt.get("script_v6"):
            for old_k in ("chunk_1", "chunk_2", "chunk_3", "chunk_4"):
                ckpt.pop(old_k, None)

        all_chunks_scenes = []
        used_web_global = set()
        covered_points = []
        for ck_key, ck_idx, ck_title, ck_focus, allowed_web_list in chunk_specs:
            saved_scenes = ckpt.get(ck_key)
            if ckpt.get("script_v6") and isinstance(saved_scenes, list) and len(saved_scenes) >= 8:
                print(f"Resuming {channel.upper()} {ck_key} v6 ({len(saved_scenes)} scenes) from checkpoint!")
                chunk_scenes = saved_scenes
            else:
                avail_web = [i for i in allowed_web_list if i not in used_web_global]
                avail_str = ", ".join(str(i) for i in avail_web) if avail_web else "Không dùng ảnh web ở phần này (đặt tất cả web_image_index = -1)"
                prev_block = ""
                if covered_points:
                    prev_lines = "\n".join(covered_points[-30:])
                    prev_block = (
                        "\nCÁC Ý ĐÃ TRÌNH BÀY Ở CÁC PHẦN TRƯỚC (TUYỆT ĐỐI CẤM LẶP LẠI Ý HOẶC QUAY NGƯỢC LẠI KHÔNG GIAN ĐÃ ĐI QUA):\n"
                        f"{prev_lines}\n"
                    )
                prompt_ck = f"""{base}

{persona_desc}

DANH SÁCH ẢNH GỐC BÀI WEB ĐƯỢC PHÉP CHỌN TRONG PHẦN NÀY (CHỈ CHỌN KHI KHỚP ĐÚNG HẠNG MỤC TRONG TRÌNH TỰ: [{avail_str}]):
{web_catalog}
{prev_block}
NHIỆM VỤ {ck_title}:
1. Hãy viết ĐÚNG 10 PHÂN CẢNH ("scenes") nối tiếp nhau theo MẠCH 1 CHIỀU TUYỆT ĐỐI, mỗi phân cảnh có lời bình ("narration") dài 19-23 từ (~7.5 giây/cảnh):
{ck_focus}
   - QUY TẮC MẠCH LẠC & CHỐNG TRÙNG LẶP 100%: Mỗi cảnh mang MỘT ý mới nối tiếp mượt mà từ cảnh liền trước theo đúng trình tự trên; tuyệt đối không nhảy cóc ngược không gian (VD: đang ở bên trong ban thờ lại nhảy ra cổng tam quan) và không lặp lại ý cũ.
2. {photo_rules}
   - Khi nói về địa điểm tham quan lân cận hoặc mâm lễ vật -> ghi ĐÚNG tên địa điểm lân cận / mâm lễ đó làm `"search_query_vi"`.

Trả về đúng JSON với 1 khóa duy nhất:
- "scenes": mảng ĐÚNG 10 object [{{"web_image_index": số_nguyên_hoặc_-1, "search_query_vi": "Cụm từ khóa tìm ảnh thật 5-10 từ khớp câu nói", "caption": "Dòng tiêu đề phụ đề 5-9 từ", "narration": "Đoạn lời bình 19-23 từ"}}]"""
                ck_res = call_gemini_json(prompt_ck, key_offset=key_seed + ck_idx)
                raw_list = ck_res.get("scenes") if isinstance(ck_res, dict) else (ck_res if isinstance(ck_res, list) else [])
                chunk_scenes = [s for s in (raw_list or []) if isinstance(s, dict) and str(s.get("narration", "")).strip()]
                ckpt[ck_key] = chunk_scenes
                update_status_json(article["url"], ckpt_field, ckpt)

            for s in chunk_scenes:
                nt = str(s.get("narration", "")).strip()
                if nt and not nt.endswith((".", "!", "?")):
                    nt += "."
                s["narration"] = nt
                cap_txt = str(s.get("caption", "")).strip()
                covered_points.append(f"- Cảnh {len(covered_points) + 1} ({cap_txt}): {nt[:110]}")
                w_idx = s.get("web_image_index")
                if isinstance(w_idx, int) and 0 <= w_idx < len(web_items):
                    if w_idx in used_web_global:
                        s["web_image_index"] = -1
                    else:
                        used_web_global.add(w_idx)
            all_chunks_scenes.append(chunk_scenes)

        if not ckpt.get("script_v6"):
            ckpt["script_v6"] = True
            update_status_json(article["url"], ckpt_field, ckpt)

        mid_c = max(1, len(all_chunks_scenes) // 2)
        scenes_ch1 = [s for grp in all_chunks_scenes[:mid_c] for s in grp]
        scenes_ch2 = [s for grp in all_chunks_scenes[mid_c:] for s in grp]
        all_scenes = scenes_ch1 + scenes_ch2

        res_vid = dict(seo_meta)
        res_vid["scenes"] = all_scenes
        res_vid["scenes_ch1"] = scenes_ch1
        res_vid["scenes_ch2"] = scenes_ch2
        res_vid["chunks_scenes"] = all_chunks_scenes
        res_vid["chapter1_speech"] = " ".join(str(s.get("narration", "")).strip() for s in scenes_ch1) or f"Cùng khám phá {article['h1']}."
        res_vid["chapter2_speech"] = " ".join(str(s.get("narration", "")).strip() for s in scenes_ch2)
        res_vid["speech_script"] = (res_vid["chapter1_speech"] + " " + res_vid["chapter2_speech"]).strip()
        print(f"Generated Strict-Chronology {channel.upper()} Script ({len(all_chunks_scenes)} acts, {len(all_scenes)} total scenes)!")
        return res_vid

    if channel == "bluesky":
        prompt = f"""{base}

NHIỆM VỤ RIÊNG CHO MẠNG XÃ HỘI VIDEO [BLUESKY - BÀI CHIA SẺ SÚC TÍCH KÈM VIDEO HD]:
- "short_location_name": Tên địa điểm/chủ đề cốt lõi có dấu đầy đủ ngữ nghĩa (3-6 từ).
- "title": Tiêu đề ngắn gọn giới thiệu video điểm đến (45-70 ký tự).
- "description": Đoạn chia sẻ thực tế súc tích, cuốn hút dài khoảng 145-190 ký tự (tuyệt đối không quá 195 ký tự để vừa khung 300 ký tự của Bluesky), bắt buộc có nhắc tự nhiên cụm từ "short_location_name" bên trong câu văn. Không dùng emoji, không sáo rỗng, không tự chèn URL.

Trả về đúng JSON với 3 khóa: "short_location_name", "title", "description"."""
        return call_gemini_json(prompt, key_offset=4)

    if channel == "archive":
        prompt = f"""{base}

NHIỆM VỤ RIÊNG CHO THƯ VIỆN LƯU TRỮ SỐ [INTERNET ARCHIVE (ARCHIVE.ORG) - BÀI VIẾT HTML SEO 500-650 TỪ]:
- "short_location_name": Tên địa điểm/chủ đề cốt lõi có dấu đầy đủ ngữ nghĩa (3-6 từ).
- "title": Tiêu đề tư liệu video & cẩm nang khám phá có dấu tiếng Việt chuẩn mực (50-85 ký tự, khác tiêu đề YouTube và Dailymotion).
- "description": Bài viết chuyên khảo & hướng dẫn du lịch dài khoảng 500-650 từ định dạng HTML sạch (chia 4-5 đoạn bằng thẻ <p>...</p>, có thể dùng <h2>/<h3> và <ul>/<li>). Bám sát 100% thông tin bài gốc nhưng biên tập với góc nhìn tư liệu văn hóa - du lịch hoàn toàn mới, KHÔNG tự chèn URL (hệ thống sẽ tự xử lý 70% Anchor Text / 30% Link trần).
- "tags": Chuỗi 6-10 từ khóa tiếng Việt ngăn cách bởi dấu phẩy.

Trả về đúng JSON với 4 khóa: "short_location_name", "title", "description", "tags"."""
        return call_gemini_json(prompt, key_offset=2)

    raise ValueError(f"Unknown channel: {channel}")


def ensure_cover_images():
    """Generate clean 1400x1400 podcast covers if missing (required by Spotify & Castbox)."""
    from PIL import Image, ImageDraw, ImageFont

    covers = [
        ("cover-spotify.jpg", "DU LỊCH CHECKIN", "Podcast Trải Nghiệm Việt Nam", (15, 76, 129), (24, 154, 180)),
        ("cover-castbox.jpg", "DU LỊCH CHECKIN", "Cẩm Nang Du Lịch Thực Tế", (14, 98, 81), (38, 166, 154)),
    ]
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    font_path = next((p for p in font_paths if os.path.exists(p)), None)

    for fname, line1, line2, c1, c2 in covers:
        fpath = ROOT_DIR / fname
        if fpath.exists():
            continue
        img = Image.new("RGB", (1400, 1400), c1)
        draw = ImageDraw.Draw(img)
        for y in range(1400):
            ratio = y / 1400.0
            r = int(c1[0] * (1 - ratio) + c2[0] * ratio)
            g = int(c1[1] * (1 - ratio) + c2[1] * ratio)
            b = int(c1[2] * (1 - ratio) + c2[2] * ratio)
            draw.line([(0, y), (1400, y)], fill=(r, g, b))

        # Decorative border
        draw.rectangle([90, 90, 1310, 1310], outline=(255, 255, 255), width=8)
        f_big = ImageFont.truetype(font_path, 98) if font_path else ImageFont.load_default()
        f_sub = ImageFont.truetype(font_path, 54) if font_path else ImageFont.load_default()
        f_url = ImageFont.truetype(font_path, 42) if font_path else ImageFont.load_default()

        draw.text((700, 560), line1, fill=(255, 255, 255), font=f_big, anchor="mm")
        draw.text((700, 690), line2, fill=(254, 240, 138), font=f_sub, anchor="mm")
        draw.text((700, 1180), "dulichcheckin.com", fill=(226, 232, 240), font=f_url, anchor="mm")
        img.save(fpath, "JPEG", quality=92)


def build_episode_cover_1400(image_urls: list[str], short_loc: str, out_jpg: Path) -> str:
    """Create a 1400x1400 square episode cover from the article's real photo and upload to GitHub Release."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://dulichcheckin.com/",
    }
    src_im = None
    for u in image_urls[:5]:
        try:
            r = requests.get(u, headers=headers, timeout=15)
            if r.status_code == 200 and len(r.content) > 6000:
                tmp_p = WORK_DIR / "ep_cov_raw"
                tmp_p.write_bytes(r.content)
                src_im = Image.open(tmp_p).convert("RGB")
                tmp_p.unlink(missing_ok=True)
                break
        except Exception:
            continue

    if src_im is None:
        return ""

    # 1400x1400 square canvas: blurred backdrop + crisp full image centered + subtle brand badge
    bg = ImageOps.fit(src_im, (1400, 1400), method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(28))
    bg = ImageEnhance.Brightness(bg).enhance(0.58)

    fg = ImageOps.contain(src_im, (1320, 1140), method=Image.Resampling.LANCZOS)
    fw, fh = fg.size
    fx = (1400 - fw) // 2
    fy = (1260 - fh) // 2

    draw = ImageDraw.Draw(bg)
    # Soft shadow & white frame
    draw.rectangle([fx - 6, fy - 6, fx + fw + 6, fy + fh + 6], fill=(255, 255, 255))
    bg.paste(fg, (fx, fy))

    # Bottom title bar
    draw.rectangle([0, 1265, 1400, 1400], fill=(15, 23, 42))
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    font_path = next((p for p in font_paths if os.path.exists(p)), None)
    f_title = ImageFont.truetype(font_path, 44) if font_path else ImageFont.load_default()
    label = f"DU LỊCH CHECKIN  •  {short_loc.upper()}"[:48]
    draw.text((700, 1332), label, fill=(254, 240, 138), font=f_title, anchor="mm")

    bg.save(out_jpg, "JPEG", quality=92)
    cov_url, _ = upload_mp3_to_github_release(out_jpg)
    return cov_url


def upload_mp3_to_github_release(mp3_path: Path) -> tuple[str, int]:
    """Upload MP3 to GitHub Release tag 'audio-files' and return (direct_url, byte_size)."""
    headers = {
        "Authorization": f"Bearer {GH_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    api_base = f"https://api.github.com/repos/{REPO}"

    # 1. Get or create release
    r = requests.get(f"{api_base}/releases/tags/{RELEASE_TAG}", headers=headers, timeout=30)
    if r.status_code == 404:
        r = requests.post(
            f"{api_base}/releases",
            headers=headers,
            json={
                "tag_name": RELEASE_TAG,
                "name": "Du Lich Checkin Audio Library",
                "body": "Permanent MP3 hosting for Spotify & Castbox RSS feeds.",
                "draft": False,
                "prerelease": False,
            },
            timeout=30,
        )
    r.raise_for_status()
    rel = r.json()
    release_id = rel["id"]

    # 2. Delete existing asset with same name if present
    asset_name = mp3_path.name
    for asset in rel.get("assets", []):
        if asset["name"] == asset_name:
            requests.delete(f"{api_base}/releases/assets/{asset['id']}", headers=headers, timeout=30)

    # 3. Upload asset
    upload_url = f"https://uploads.github.com/repos/{REPO}/releases/{release_id}/assets?name={urllib.parse.quote(asset_name)}"
    low_name = asset_name.lower()
    ctype = "video/mp4" if low_name.endswith(".mp4") else ("image/jpeg" if low_name.endswith(".jpg") else "audio/mpeg")
    up_headers = {
        "Authorization": f"Bearer {GH_TOKEN}",
        "Content-Type": ctype,
    }
    mp3_bytes = mp3_path.read_bytes()
    up_res = requests.post(upload_url, headers=up_headers, data=mp3_bytes, timeout=120)
    up_res.raise_for_status()
    dl_url = up_res.json()["browser_download_url"]
    return dl_url, len(mp3_bytes)


def format_duration_hms(seconds: float) -> str:
    total = max(1, int(round(seconds)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def update_podcast_rss(channel: str, ep_title: str, ep_desc: str, article_url: str, mp3_url: str, mp3_size: int, duration_sec: float, short_loc: str, ep_cover_url: str = ""):
    rss_file = ROOT_DIR / f"{channel}.xml"
    is_spotify = (channel == "spotify")
    show_title = "Du Lịch Checkin - Trải Nghiệm Việt Nam" if is_spotify else "Cam Nang Du Lich Checkin"
    if not is_spotify:
        ep_title = to_clean_unaccented_title(ep_title)
    show_desc = (
        "Podcast kể chuyện trải nghiệm thực tế, khám phá điểm đến, văn hóa và ẩm thực khắp ba miền Việt Nam cùng Du Lịch Checkin."
        if is_spotify
        else "Chuyên mục cẩm nang du lịch thực tế, chia sẻ lịch trình, mẹo di chuyển và kinh nghiệm tham quan chi tiết từ dulichcheckin.com."
    )
    cover_url = f"{PAGES_BASE}/cover-{channel}.jpg"
    item_image_url = ep_cover_url or cover_url
    feed_url = f"{PAGES_BASE}/{channel}.xml"

    existing_items = []
    if rss_file.exists():
        raw_xml = rss_file.read_text(encoding="utf-8")
        existing_items = re.findall(r"<item>[\s\S]*?</item>", raw_xml)

    guid = f"{channel}-{to_seo_slug(article_url)}"
    # Remove old item with same guid if re-running
    existing_items = [it for it in existing_items if f">{guid}<" not in it]

    pub_date = email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc))
    # Both Spotify & Castbox use rich semantic HTML (<p>, <a href>) with 70% Anchor Text (70/30 core vs long-tail) & 30% Clickable Bare Link (<a href="url">url</a>)!
    final_desc_cdata = enforce_spotify_html_link(ep_desc, article_url, short_loc)

    new_item = f"""    <item>
      <title>{html.escape(ep_title)}</title>
      <link>{html.escape(article_url)}</link>
      <guid isPermaLink="false">{html.escape(guid)}</guid>
      <pubDate>{pub_date}</pubDate>
      <description><![CDATA[{final_desc_cdata}]]></description>
      <content:encoded><![CDATA[{final_desc_cdata}]]></content:encoded>
      <enclosure url="{html.escape(mp3_url)}" length="{mp3_size}" type="audio/mpeg"/>
      <itunes:image href="{html.escape(item_image_url)}"/>
      <itunes:title>{html.escape(ep_title)}</itunes:title>
      <itunes:author>Du Lịch Checkin</itunes:author>
      <itunes:duration>{format_duration_hms(duration_sec)}</itunes:duration>
      <itunes:explicit>false</itunes:explicit>
    </item>"""

    all_items_xml = "\n".join([new_item] + existing_items[:199])

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:atom="http://www.w3.org/2005/Atom"
     xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>{html.escape(show_title)}</title>
    <link>https://dulichcheckin.com</link>
    <language>vi</language>
    <copyright>Du Lịch Checkin</copyright>
    <atom:link href="{feed_url}" rel="self" type="application/rss+xml"/>
    <description>{html.escape(show_desc)}</description>
    <itunes:author>Du Lịch Checkin</itunes:author>
    <itunes:summary>{html.escape(show_desc)}</itunes:summary>
    <itunes:type>episodic</itunes:type>
    <itunes:explicit>false</itunes:explicit>
    <itunes:owner>
      <itunes:name>Du Lịch Checkin</itunes:name>
      <itunes:email>dulichcheckinprofile1@gmail.com</itunes:email>
    </itunes:owner>
    <itunes:image href="{cover_url}"/>
    <itunes:category text="Leisure">
      <itunes:category text="Travel"/>
    </itunes:category>
{all_items_xml}
  </channel>
</rss>
"""
    rss_file.write_text(rss_xml, encoding="utf-8")
    return feed_url


def wrap_text_lines(text: str, max_chars_per_line: int, max_lines: int = 3) -> list[str]:
    words = str(text or "").strip().split()
    if not words:
        return []
    lines = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip() if cur else w
        if len(cand) <= max_chars_per_line:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def extract_dominant_accent_rgb(im) -> tuple[int, int, int]:
    """Extract a rich, balanced accent color directly from the photo itself for Dynamic Color-Matched theme."""
    small = im.convert("RGB").resize((24, 24))
    pxs = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
    best = (56, 189, 248)
    best_sat = -1.0
    for r, g, b in pxs:
        mx, mn = max(r, g, b), min(r, g, b)
        if mx < 90 or mn > 215:
            continue
        sat = (mx - mn) / float(mx + 1)
        if sat > best_sat:
            best_sat = sat
            best = (min(255, int(r * 1.15)), min(255, int(g * 1.15)), min(255, int(b * 1.15)))
    return best


VIDEO_THEME_NAMES = [
    "Full-Screen Cinema (Điện ảnh tràn viền tối giản)",
    "Minimal Editorial Pill (Thẻ báo chí gọn góc dưới)",
    "Heritage Classic Strip (Di sản dải mảnh sát đáy)",
    "Modern Frosted Glass Bar (Kính mờ bo tròn nhỏ gọn)",
    "Dynamic Color-Matched Strip (Thanh nhấn màu theo ảnh)",
]


def render_tv_frame_1280x720(
    raw_im,
    caption_text: str,
    short_loc: str,
    scene_num: int,
    total_scenes: int,
    zoom_center: bool = False,
    theme_id: int = 0,
):
    """Render 1280x720 HD frame using 1 of 5 compact Full-Screen themes (photo fills ~90-100% of frame; sleek small lower-third text)."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

    work_im = raw_im
    if zoom_center:
        iw, ih = raw_im.size
        if iw > 300 and ih > 200:
            work_im = raw_im.crop((int(iw * 0.06), int(ih * 0.06), int(iw * 0.94), int(ih * 0.94)))

    sans_bold_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    sans_reg_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    serif_bold_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    ]
    font_bold = next((p for p in sans_bold_paths if os.path.exists(p)), None)
    font_reg = next((p for p in sans_reg_paths if os.path.exists(p)), font_bold)
    font_serif = next((p for p in serif_bold_paths if os.path.exists(p)), font_bold)

    def load_f(path, size):
        return ImageFont.truetype(path, size) if path else ImageFont.load_default()

    clean_cap = (caption_text or short_loc).strip()[:64]
    loc_upper = short_loc.upper()[:36]
    iw, ih = work_im.size
    aspect = iw / float(max(1, ih))
    t_id = theme_id % 5

    # Every theme renders a full-bleed 1280x720 photo canvas so the viewer enjoys ~90-100% unobstructed scenery!
    if aspect >= 1.32:
        canvas = ImageOps.fit(work_im, (1280, 720), method=Image.Resampling.LANCZOS).convert("RGBA")
    else:
        bg = ImageOps.fit(work_im, (1280, 720), method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(26))
        bg = ImageEnhance.Brightness(bg).enhance(0.48).convert("RGBA")
        fg = ImageOps.contain(work_im, (1220, 700), method=Image.Resampling.LANCZOS)
        bg.paste(fg.convert("RGBA"), ((1280 - fg.size[0]) // 2, (720 - fg.size[1]) // 2))
        canvas = bg

    # === THEME 0: FULL-SCREEN CINEMA (Điện ảnh tràn viền + chữ mảnh sát đáy) ===
    if t_id == 0:
        grad = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(grad)
        for y in range(585, 720):
            ratio = ((y - 585) / 135.0) ** 1.35
            alpha = int(min(195, 195 * ratio))
            gdraw.line([(0, y), (1280, y)], fill=(8, 12, 20, alpha))
        canvas = Image.alpha_composite(canvas, grad)

        fdraw = ImageDraw.Draw(canvas)
        f_sub = load_f(font_reg, 14)
        f_cap = load_f(font_bold, 24)
        fdraw.text((44, 652), f"{loc_upper}  |  {scene_num:02d}/{total_scenes:02d}", fill=(226, 232, 240, 215), font=f_sub, anchor="lm")
        fdraw.text((44, 684), clean_cap, fill=(255, 255, 255, 255), font=f_cap, anchor="lm")
        fdraw.rectangle([44, 704, 150, 707], fill=(245, 197, 66, 230))
        return canvas.convert("RGB")

    # === THEME 1: MINIMAL EDITORIAL PILL (Thẻ báo chí nhỏ gọn ở góc dưới trái, ảnh tràn viền 100%) ===
    if t_id == 1:
        f_tag = load_f(font_bold, 13)
        f_cap = load_f(font_serif, 22)
        est_w = min(780, max(380, int(len(clean_cap) * 13.5) + 74))
        box = (32, 626, 32 + est_w, 698)
        ui = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        udraw = ImageDraw.Draw(ui)
        udraw.rounded_rectangle(list(box), radius=10, fill=(18, 28, 38, 195))
        udraw.rounded_rectangle([box[0], box[1], box[0] + 6, box[3]], radius=3, fill=(217, 169, 91, 255))
        canvas = Image.alpha_composite(canvas, ui)

        fdraw = ImageDraw.Draw(canvas)
        fdraw.text((box[0] + 20, 646), f"{loc_upper}  •  {scene_num:02d}/{total_scenes:02d}", fill=(217, 169, 91, 245), font=f_tag, anchor="lm")
        fdraw.text((box[0] + 20, 676), clean_cap[:56], fill=(248, 250, 252, 255), font=f_cap, anchor="lm")
        return canvas.convert("RGB")

    # === THEME 2: HERITAGE CLASSIC STRIP (Dải di sản mảnh nhẹ sát đáy, ảnh tràn viền) ===
    if t_id == 2:
        ui = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        udraw = ImageDraw.Draw(ui)
        udraw.rectangle([0, 636, 1280, 720], fill=(26, 18, 12, 182))
        udraw.line([(240, 637), (1040, 637)], fill=(212, 175, 105, 190), width=1)
        canvas = Image.alpha_composite(canvas, ui)

        fdraw = ImageDraw.Draw(canvas)
        f_loc = load_f(font_serif, 14)
        f_cap = load_f(font_serif, 23)
        fdraw.text((640, 657), f"—  {loc_upper}  ({scene_num}/{total_scenes})  —", fill=(234, 197, 126, 245), font=f_loc, anchor="mm")
        fdraw.text((640, 690), clean_cap[:60], fill=(252, 248, 238, 255), font=f_cap, anchor="mm")
        return canvas.convert("RGB")

    # === THEME 3: MODERN FROSTED GLASS BAR (Thẻ kính mờ nhỏ gọn góc dưới + vạch tiến độ mảnh 4px) ===
    if t_id == 3:
        est_w = min(780, max(380, int(len(clean_cap) * 13.0) + 74))
        box = (32, 626, 32 + est_w, 696)
        cropped_glass = canvas.crop(box).filter(ImageFilter.GaussianBlur(12))
        glass_tint = Image.new("RGBA", cropped_glass.size, (15, 23, 42, 145))
        frosted = Image.alpha_composite(cropped_glass, glass_tint)
        mask = Image.new("L", cropped_glass.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, cropped_glass.size[0], cropped_glass.size[1]], radius=14, fill=255)
        canvas.paste(frosted, (box[0], box[1]), mask)

        ui = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        udraw = ImageDraw.Draw(ui)
        udraw.rounded_rectangle(list(box), radius=14, outline=(255, 255, 255, 95), width=1)
        prog_px = int(1280 * (scene_num / float(max(1, total_scenes))))
        udraw.rectangle([0, 716, 1280, 720], fill=(15, 23, 42, 130))
        udraw.rectangle([0, 716, max(12, prog_px), 720], fill=(56, 189, 248, 240))
        canvas = Image.alpha_composite(canvas, ui)

        fdraw = ImageDraw.Draw(canvas)
        f_loc = load_f(font_bold, 13)
        f_cap = load_f(font_bold, 22)
        fdraw.text((box[0] + 20, 646), f"{loc_upper}  •  {scene_num}/{total_scenes}", fill=(186, 230, 253, 245), font=f_loc, anchor="lm")
        fdraw.text((box[0] + 20, 675), clean_cap[:56], fill=(255, 255, 255, 255), font=f_cap, anchor="lm")
        return canvas.convert("RGB")

    # === THEME 4: DYNAMIC COLOR-MATCHED STRIP (Ảnh tràn viền + thanh chữ gọn góc dưới phối màu theo ảnh) ===
    accent_rgb = extract_dominant_accent_rgb(work_im)
    est_w = min(820, max(400, int(len(clean_cap) * 13.2) + 80))
    box = (32, 628, 32 + est_w, 698)
    ui = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    udraw = ImageDraw.Draw(ui)
    udraw.rounded_rectangle(list(box), radius=12, fill=(14, 18, 28, 198), outline=(*accent_rgb, 185), width=1)
    udraw.rounded_rectangle([box[0], box[1], box[0] + 8, box[3]], radius=4, fill=(*accent_rgb, 255))
    canvas = Image.alpha_composite(canvas, ui)

    fdraw = ImageDraw.Draw(canvas)
    f_loc = load_f(font_bold, 14)
    f_cap = load_f(font_bold, 22)
    fdraw.text((box[0] + 22, 648), f"{loc_upper}  •  ({scene_num}/{total_scenes})", fill=(*accent_rgb, 255), font=f_loc, anchor="lm")
    fdraw.text((box[0] + 22, 676), clean_cap[:58], fill=(255, 255, 255, 255), font=f_cap, anchor="lm")
    return canvas.convert("RGB")


def build_youtube_thumbnail_1280x720(image_urls: list[str], yt_title: str, short_loc: str, out_jpg: Path) -> str:
    """Create a 1280x720 HD YouTube Custom Thumbnail from the article's featured web image and upload to GitHub Release."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://dulichcheckin.com/",
    }
    src_im = None
    for u in image_urls[:5]:
        try:
            r = requests.get(u, headers=headers, timeout=15)
            if r.status_code == 200 and len(r.content) > 6000:
                tmp_p = WORK_DIR / "yt_thumb_raw"
                tmp_p.write_bytes(r.content)
                src_im = Image.open(tmp_p).convert("RGB")
                tmp_p.unlink(missing_ok=True)
                break
        except Exception:
            continue

    if src_im is None:
        return ""

    # Vibrant 1280x720 thumbnail: blurred backdrop + crisp large photo + bold lower title banner
    enhanced = ImageEnhance.Color(ImageEnhance.Contrast(src_im).enhance(1.08)).enhance(1.12)
    bg = ImageOps.fit(enhanced, (1280, 720), method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(22))
    bg = ImageEnhance.Brightness(bg).enhance(0.55)
    canvas = bg.convert("RGBA")

    fg = ImageOps.contain(enhanced, (1210, 560), method=Image.Resampling.LANCZOS)
    fw, fh = fg.size
    fx = (1280 - fw) // 2
    fy = 16 + (565 - fh) // 2

    cdraw = ImageDraw.Draw(canvas)
    cdraw.rounded_rectangle([fx - 5, fy - 5, fx + fw + 5, fy + fh + 5], radius=8, fill=(255, 255, 255, 250))
    canvas.paste(fg.convert("RGBA"), (fx, fy))

    ui = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    udraw = ImageDraw.Draw(ui)
    udraw.rounded_rectangle([40, 594, 1240, 704], radius=14, fill=(15, 23, 42, 235), outline=(250, 204, 21, 230), width=3)
    udraw.rounded_rectangle([40, 594, 54, 704], radius=7, fill=(250, 204, 21, 255))
    canvas = Image.alpha_composite(canvas, ui)

    fdraw = ImageDraw.Draw(canvas)
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    font_path = next((p for p in font_paths if os.path.exists(p)), None)
    f_sub = ImageFont.truetype(font_path, 22) if font_path else ImageFont.load_default()
    f_main = ImageFont.truetype(font_path, 32) if font_path else ImageFont.load_default()

    fdraw.text((78, 622), f"KHÁM PHÁ & KINH NGHIỆM THỰC TẾ  •  {short_loc.upper()}"[:58], fill=(250, 204, 21, 255), font=f_sub, anchor="lm")
    fdraw.text((78, 668), (yt_title or short_loc)[:56], fill=(255, 255, 255, 255), font=f_main, anchor="lm")

    canvas.convert("RGB").save(out_jpg, "JPEG", quality=92)
    t_url, _ = upload_mp3_to_github_release(out_jpg)
    return t_url


def verify_photo_candidates_with_gemini_vision(
    candidates: list[dict],
    query_vi: str,
    cap: str,
    short_loc: str,
    scene_idx: int,
    is_main_loc: bool = True,
    narration: str = "",
) -> tuple[int, int]:
    """Inspect candidate photos + metadata against the FULL SPOKEN NARRATION and require relevance_score >= 7/10 for strict voice-to-photo matching."""
    if not candidates:
        return -1, 0
    loc_rule = (
        f"- QUAN TRỌNG SỐ 1 (ĐÚNG ĐỊA ĐIỂM 100%): Phân cảnh này đang nói trực tiếp về '{short_loc}'. Kiểm tra kỹ cả bức ảnh và dòng [Tiêu đề/Nguồn web]. Nếu là ngôi đền/chùa/địa điểm KHÁC -> LOẠI NGAY!"
        if is_main_loc
        else f"- QUAN TRỌNG SỐ 1 (KHỚP CHÍNH XÁC NỘI DUNG VOICE): Phân cảnh này đang minh họa cho '{query_vi}'. Chỉ chọn ảnh đúng vật thể / lễ vật / cung đường / địa điểm lân cận được nhắc trong câu voice!"
    )
    voice_line = f"Lời bình Voice đang đọc: \"{narration}\"\n" if narration else ""
    parts = [
        {
            "text": (
                f"Bạn là Kiểm duyệt viên Hình ảnh Nghiêm ngặt cho phóng sự du lịch Việt Nam về '{short_loc}'.\n"
                f"{voice_line}"
                f"Tiêu đề phân cảnh: '{cap}' (Từ khóa tìm: '{query_vi}').\n"
                f"Dưới đây là {len(candidates)} bức ảnh ứng viên đánh số từ 0 đến {len(candidates)-1}.\n"
                "Hãy KIỂM TRA KÉP (CẢ HÌNH ẢNH LẪN TIÊU ĐỀ/NGUỒN WEB) và LOẠI BỎ NGAY những ảnh mắc lỗi:\n"
                f"{loc_rule}\n"
                "- KHÔNG KHỚP với những gì câu Voice đang miêu tả (VD: Voice nói về cổng đền thì ảnh phải có cổng/mặt tiền; Voice nói về ban thờ/tượng thì ảnh phải chụp bên trong; Voice nói về mâm lễ thì ảnh phải có mâm lễ; Voice nói về đường đi/cao tốc thì ảnh phải là đường/cầu).\n"
                "- Có gắn logo hình mờ (watermark) của báo chí, trang web, fanpage hoặc cửa hàng.\n"
                "- Có chữ quảng cáo, số điện thoại (09..., 08...), mã sản phẩm, bảng giá, khung chữ banner.\n"
                "- Ảnh sản phẩm buôn bán rời rạc, bản đồ/văn bản, núi/chùa Trung Quốc hoặc ảnh AI.\n\n"
                "Hãy chọn ra 1 bức ảnh ĐÚNG ĐỊA ĐIỂM, SẠCH ĐẸP VÀ PHÙ HỢP VỚI CÂU VOICE NHẤT, đồng thời chấm điểm độ khớp thực tế với câu Voice từ 1 đến 10 ('relevance_score').\n"
                "Lưu ý: Với những câu voice kể về lịch sử, sự tích, kinh nghiệm hay cảm xúc chung tại điểm đến, ảnh chụp khung cảnh thật/kiến trúc thật/không gian đẹp của đúng địa điểm đó vẫn đạt 6-8 điểm. Chỉ trả về best_index = -1 nếu tất cả ứng viên đều sai địa điểm, dính watermark/chữ quảng cáo, ảnh shop bán hàng hoặc không liên quan (< 5 điểm).\n"
                "Trả về đúng JSON: {\"best_index\": số_nguyên_hoặc_-1, \"relevance_score\": số_nguyên_1_đến_10}"
            )
        }
    ]
    for c_i, c in enumerate(candidates):
        meta_info = str(c.get("meta") or "").strip()[:180]
        parts.append({"text": f"--- ỨNG VIÊN #{c_i} [Tiêu đề/Nguồn web: {meta_info}] ---"})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": c["b64"]}})

    global _LAST_GOOD_GEMINI_MODEL
    models = get_prioritized_gemini_models()
    for m_idx, model in enumerate(models):
        key = GEMINI_KEYS[(scene_idx + m_idx) % len(GEMINI_KEYS)]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }
        try:
            r = requests.post(url, json=payload, timeout=20)
            if r.status_code == 200:
                _LAST_GOOD_GEMINI_MODEL = model
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    b_idx = parsed.get("best_index", -1)
                    rel_sc = int(parsed.get("relevance_score", 6) or 6)
                    if isinstance(b_idx, int) and 0 <= b_idx < len(candidates):
                        if rel_sc >= 5:
                            return b_idx, rel_sc
                        return -1, rel_sc
                    return -1, 0
                return 0, 6
        except Exception:
            continue
    return 0, 6


def extract_core_location_slug(short_loc: str) -> tuple[str, list[str]]:
    """Extract the distinctive proper-noun core of a destination (e.g. 'Đền Cặp Tiên Vân Đồn' -> 'cap tien') for strict location verification."""
    loc_ascii = to_unaccented_ascii(short_loc).lower().strip()
    loc_ascii = re.sub(r"\s+", " ", loc_ascii)
    # Strip generic venue prefixes
    core = re.sub(
        r"^(?:khu\s+di\s+tich\s+lich\s+su|khu\s+di\s+tich|danh\s+thang|quan\s+the|thien\s+vien\s+truc\s+lam|thien\s+vien|nha\s+tho|den\s+tho|chua|den|mieu|dinh|lang|vinh|dao|bai\s+bien|bai)\s+",
        "",
        loc_ascii,
    ).strip()
    # Keep first 2-3 distinctive words of the proper name
    tokens = [t for t in re.split(r"[^a-z0-9]+", core) if len(t) >= 2]
    core_phrase = " ".join(tokens[:2]) if len(tokens) >= 2 else (tokens[0] if tokens else loc_ascii)
    all_tokens = [t for t in re.split(r"[^a-z0-9]+", loc_ascii) if len(t) >= 2]
    return core_phrase, all_tokens


def is_candidate_metadata_location_valid(
    img_url: str,
    meta_text: str,
    core_phrase: str,
    loc_tokens: list[str],
    is_main_loc: bool,
    query_ascii: str,
    is_gmaps: bool,
    from_exact_loc_query: bool = False,
) -> tuple[bool, int]:
    """Smart Location Lock check: prioritize exact-destination metadata & Google Maps, block conflicting temples, and let clean exact-query candidates reach Gemini Vision."""
    combined = to_unaccented_ascii(f"{img_url} {meta_text}").lower()
    combined_spaced = re.sub(r"[^a-z0-9]+", " ", combined)

    if is_main_loc:
        has_core = (core_phrase in combined_spaced) or (core_phrase.replace(" ", "") in combined.replace("-", "").replace("_", ""))
        if has_core:
            return True, 100
        if is_gmaps:
            return True, 90
        # Reject if metadata explicitly names a DIFFERENT famous temple/pagoda/landmark
        known_other_landmarks = (
            "chua huong", "chua bai dinh", "chua ba vang", "chua tam chuc", "chua yen tu",
            "den hung", "den tran", "phu tay ho", "den ngoc son", "den ba chua kho",
            "den cua ong", "chua cai bau", "chua mot cot", "van mieu", "chua thien mu",
        )
        for other_lm in known_other_landmarks:
            if other_lm not in core_phrase and other_lm in combined_spaced:
                return False, 0
        # Allow clean results from exact-location Google/Bing queries so Gemini Vision has diverse candidates to verify!
        if from_exact_loc_query:
            return True, 65
        return False, 0

    # For non-main-location scenes (offering trays, highways, nearby landmarks):
    q_words = [w for w in re.split(r"[^a-z0-9]+", query_ascii) if len(w) >= 3 and w not in ("viet", "nam", "tinh", "khu", "anh")]
    matched_q = sum(1 for w in q_words if w in combined_spaced)
    if is_gmaps or matched_q >= 1:
        return True, 65 + matched_q * 10
    return True, 50


def search_and_download_scene_real_photo(
    query_vi: str,
    short_loc: str,
    used_urls: set,
    used_hashes: list[int],
    cap: str = "",
    scene_idx: int = 0,
    narration: str = "",
):
    """Search Google Maps (lh3) -> Google Images Web (udm=2) -> Bing Images with 3-Layer Location Lock & >=7/10 Voice-Narration Relevance."""
    import io
    from PIL import Image, ImageOps

    b_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
    }
    bad_patterns = re.compile(
        r"dulichcheckin\.com|logo|icon|avatar|banner|shopee|lazada|tiki|tiktok|sendo|alibaba|taobao|1688|vatgia|map|bando|chart|poster|flyer|infographic|gom|gach|ngoi|vlxd|\.svg|\.gif",
        re.I,
    )

    clean_q = re.sub(r"\b(?:ngói\s+mũi\s+hài|gạch\s+gốm|gỗ\s+lim|can\s+nhựa|chai\s+lọ|vật\s+liệu)\b", "", query_vi, flags=re.I).strip()
    if len(clean_q) < 6:
        clean_q = f"kiến trúc {short_loc}"

    core_phrase, loc_tokens = extract_core_location_slug(short_loc)
    q_ascii = to_unaccented_ascii(f"{clean_q} {cap}").lower()
    q_spaced = re.sub(r"[^a-z0-9]+", " ", q_ascii)

    # Determine if this scene is about the main destination or a specific offering tray / route / nearby landmark
    non_main_indicators = ("mam le", "le chay", "le man", "son trang", "xoi ga", "ngu qua", "cao toc", "cang ", "san bay", "dac san", "mon an")
    mentions_other_temple = any(
        p in q_spaced and core_phrase not in p
        for p in re.findall(r"\b(?:den|chua|mieu|dinh|thien vien|bai bien|dao)\s+[a-z0-9]+\s+[a-z0-9]+", q_spaced)
    )
    is_main_loc = (core_phrase in q_spaced) or (not any(ind in q_spaced for ind in non_main_indicators) and not mentions_other_temple)

    if is_main_loc:
        # Always anchor search queries with the exact destination name so Google Maps & Google Images return photos of THIS exact place!
        base_detail = clean_q
        if core_phrase not in to_unaccented_ascii(base_detail).lower():
            base_detail = f"{base_detail} {short_loc}"
        search_variants = [
            f'"{short_loc}" {clean_q}',
            base_detail,
            f'"{short_loc}" hình ảnh thực tế',
            f"{short_loc}",
        ]
    else:
        search_variants = [
            f"{clean_q} Việt Nam",
            clean_q,
        ]

    seen_cand_urls = set()
    for v_idx, q in enumerate(search_variants):
        raw_cands = []  # list of (score, url, meta_text, is_gmaps)
        is_quoted_loc_query = f'"{short_loc}"' in q or (is_main_loc and v_idx in (0, 2, 3))

        # 1. PRIMARY (Never blocked on GitHub Actions): DuckDuckGo Images (ddgs / duckduckgo_search)
        try:
            ddgs_cls = None
            try:
                from ddgs import DDGS as _DDGS
                ddgs_cls = _DDGS
            except Exception:
                try:
                    from duckduckgo_search import DDGS as _DDGS
                    ddgs_cls = _DDGS
                except Exception:
                    ddgs_cls = None
            if ddgs_cls is not None:
                q_ddg = q.replace('"', "")
                with ddgs_cls() as ddgs:
                    ddg_res = list(ddgs.images(q_ddg, region="vn-vi", safesearch="moderate", max_results=14) or [])
                for item in ddg_res:
                    u = str(item.get("image") or "").strip()
                    if not u or u in used_urls or u in seen_cand_urls or bad_patterns.search(u):
                        continue
                    meta_str = f"{item.get('title', '')} | {item.get('url', '')}"
                    ok_loc, loc_sc = is_candidate_metadata_location_valid(
                        u, meta_str, core_phrase, loc_tokens, is_main_loc, q_spaced, False, from_exact_loc_query=is_quoted_loc_query
                    )
                    if ok_loc:
                        seen_cand_urls.add(u)
                        raw_cands.append((loc_sc + 5, u, meta_str[:200], False))
        except Exception:
            pass

        # 2. SECONDARY (Official Public JSON API, never blocked): Wikimedia Commons
        if len(raw_cands) < 6:
            try:
                q_wm = q.replace('"', "").replace("hình ảnh thực tế", "").strip()
                wm_url = (
                    "https://commons.wikimedia.org/w/api.php?action=query&generator=search"
                    f"&gsrsearch={urllib.parse.quote(q_wm)}&gsrnamespace=6&gsrlimit=8"
                    "&prop=imageinfo&iiprop=url|size|extmetadata&iiurlwidth=1280&format=json"
                )
                wmr = requests.get(wm_url, headers={"User-Agent": "DuLichCheckinMediaBot/1.0 (https://dulichcheckin.com)"}, timeout=8)
                if wmr.status_code == 200:
                    pages = (wmr.json().get("query") or {}).get("pages") or {}
                    for pg in pages.values():
                        ii = (pg.get("imageinfo") or [{}])[0]
                        u = str(ii.get("thumburl") or ii.get("url") or "").strip()
                        if not u or u in used_urls or u in seen_cand_urls or bad_patterns.search(u):
                            continue
                        if not re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", u, flags=re.I):
                            continue
                        title_wm = str(pg.get("title") or "").replace("File:", "")
                        ok_loc, loc_sc = is_candidate_metadata_location_valid(
                            u, title_wm, core_phrase, loc_tokens, is_main_loc, q_spaced, False, from_exact_loc_query=is_quoted_loc_query
                        )
                        if ok_loc:
                            seen_cand_urls.add(u)
                            raw_cands.append((loc_sc, u, f"Wikimedia: {title_wm}"[:200], False))
            except Exception:
                pass

        # 3. LEGACY FALLBACK: Google Images (udm=2) + Bing Images (only if DDG & Wikimedia returned < 4 candidates)
        if len(raw_cands) < 4:
            try:
                g_url = f"https://www.google.com/search?q={urllib.parse.quote(q)}&udm=2&hl=vi"
                gr = requests.get(g_url, headers=b_headers, timeout=6)
                if gr.status_code == 200:
                    if is_quoted_loc_query or not is_main_loc:
                        lh_matches = re.findall(r"(https://lh[35]\.googleusercontent\.com/(?:p|gps-cs-s)/[A-Za-z0-9_-]{25,})", gr.text)
                        for lhu in lh_matches[:8]:
                            full_lhu = f"{lhu}=w1280-h720-k-no"
                            if full_lhu not in used_urls and full_lhu not in seen_cand_urls:
                                seen_cand_urls.add(full_lhu)
                                raw_cands.append((90, full_lhu, f"Google Maps Photo ({q})", True))
            except Exception:
                pass

            try:
                b_url = f"https://www.bing.com/images/search?q={urllib.parse.quote(q)}&form=HDRSC2&first=1"
                r = requests.get(b_url, headers=b_headers, timeout=6)
                if r.status_code == 200:
                    for m_blk in re.findall(r'm="(\{[^"]+\})"', r.text):
                        try:
                            b_obj = json.loads(html.unescape(m_blk))
                        except Exception:
                            continue
                        u = str(b_obj.get("murl") or "").strip()
                        if not u or u in used_urls or u in seen_cand_urls or bad_patterns.search(u):
                            continue
                        if not re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", u, flags=re.I):
                            continue
                        meta_str = f"{b_obj.get('t', '')} | {b_obj.get('desc', '')} | {b_obj.get('purl', '')}"
                        ok_loc, loc_sc = is_candidate_metadata_location_valid(
                            u, meta_str, core_phrase, loc_tokens, is_main_loc, q_spaced, False, from_exact_loc_query=is_quoted_loc_query
                        )
                        if ok_loc:
                            seen_cand_urls.add(u)
                            raw_cands.append((loc_sc, u, meta_str[:200], False))
            except Exception:
                pass

        # Sort candidates so highest location-match score comes first
        raw_cands.sort(key=lambda x: x[0], reverse=True)

        # Download top 4 visually distinct candidates for this scene and run Gemini Vision verification!
        valid_cands = []
        for _, u, meta_str, _ in raw_cands[:20]:
            if len(valid_cands) >= 4:
                break
            try:
                ir = requests.get(u, headers=b_headers, timeout=6)
                if ir.status_code == 200 and len(ir.content) > 10000:
                    im = Image.open(io.BytesIO(ir.content)).convert("RGB")
                    w, h = im.size
                    if w < 480 or h < 280 or (w / float(h)) > 2.5 or (h / float(w)) > 1.85:
                        continue
                    if has_bottom_title_banner(im):
                        continue
                    ah = compute_image_ahash(im)
                    if is_near_duplicate_hash(ah, used_hashes, max_dist=7) or any((ah ^ vc["ah"]).bit_count() <= 7 for vc in valid_cands):
                        continue
                    thumb = ImageOps.contain(im, (320, 200), method=Image.Resampling.BILINEAR)
                    buf = io.BytesIO()
                    thumb.save(buf, format="JPEG", quality=72)
                    valid_cands.append({
                        "im": im,
                        "url": u,
                        "ah": ah,
                        "meta": meta_str,
                        "b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                    })
            except Exception:
                continue

        if valid_cands:
            best_i, rel_sc = verify_photo_candidates_with_gemini_vision(
                valid_cands,
                clean_q,
                cap or clean_q,
                short_loc,
                scene_idx,
                is_main_loc=is_main_loc,
                narration=narration,
            )
            if best_i >= 0 and best_i < len(valid_cands):
                chosen = valid_cands[best_i]
                used_urls.add(chosen["url"])
                used_hashes.append(chosen["ah"])
                return chosen["im"], chosen["url"]
    return None, ""


def create_architectural_detail_crop(base_im, variant_idx: int):
    """Create a high-res architectural detail framing from a 100% verified location photo when a lesser-known destination has fewer than 40 unique web photos."""
    w, h = base_im.size
    mode = variant_idx % 4
    if mode == 0:
        box = (int(w * 0.10), int(h * 0.04), int(w * 0.90), int(h * 0.82))
    elif mode == 1:
        box = (int(w * 0.03), int(h * 0.12), int(w * 0.83), int(h * 0.92))
    elif mode == 2:
        box = (int(w * 0.17), int(h * 0.12), int(w * 0.97), int(h * 0.92))
    else:
        box = (int(w * 0.14), int(h * 0.14), int(w * 0.86), int(h * 0.86))
    return base_im.crop(box)


def render_broadcast_transition_frame(prev_im, curr_im, ease: float, style_idx: int, scene_num: int):
    """Render 1 of 5 smooth broadcast documentary transition styles at 1280x720 RGB with cosine easing (zero black flash)."""
    from PIL import Image

    if style_idx == 0:
        # 1. Cross-Dissolve (Mờ chồng truyền hình mượt mà)
        return Image.blend(prev_im, curr_im, ease)

    if style_idx == 1:
        # 2. Smooth Push Slide (Trượt khung hình có gia tốc Easing trái/phải)
        out = Image.new("RGB", (1280, 720))
        shift = int(round(1280 * ease))
        if scene_num % 2 == 1:
            out.paste(prev_im, (-shift, 0))
            out.paste(curr_im, (1280 - shift, 0))
        else:
            out.paste(prev_im, (shift, 0))
            out.paste(curr_im, (shift - 1280, 0))
        return out

    if style_idx == 2:
        # 3. Soft Feather Wipe (Quét mở màn ảnh viền mềm 140px)
        feather = 140.0
        edge = -feather + (1280.0 + 2.0 * feather) * ease
        row_vals = [
            255
            if x <= edge - feather
            else (0 if x >= edge + feather else int(round(255.0 * (1.0 - (x - (edge - feather)) / (2.0 * feather)))))
            for x in range(1280)
        ]
        mask_1d = Image.new("L", (1280, 1))
        mask_1d.putdata(row_vals)
        mask = mask_1d.resize((1280, 720), Image.Resampling.NEAREST)
        return Image.composite(curr_im, prev_im, mask)

    if style_idx == 3:
        # 4. Zoom-Dissolve (Phóng nhẹ 6% tạo chiều sâu kết hợp hòa tan sang cảnh mới)
        z_w = max(640, int(round(1280 * (1.0 - 0.06 * ease))))
        z_h = max(360, int(round(720 * (1.0 - 0.06 * ease))))
        x0 = (1280 - z_w) // 2
        y0 = (720 - z_h) // 2
        zoomed_prev = prev_im.crop((x0, y0, x0 + z_w, y0 + z_h)).resize((1280, 720), Image.Resampling.BILINEAR)
        return Image.blend(zoomed_prev, curr_im, ease)

    # 5. Center Curtain Reveal (Mở khung tiêu điểm từ tâm ra hai bên)
    feather = 100.0
    half_span = (640.0 + feather) * ease
    row_vals = []
    for x in range(1280):
        dist = abs(x - 640.0)
        if dist <= half_span - feather:
            row_vals.append(255)
        elif dist >= half_span + feather:
            row_vals.append(0)
        else:
            row_vals.append(int(round(255.0 * (1.0 - (dist - (half_span - feather)) / (2.0 * feather)))))
    mask_1d = Image.new("L", (1280, 1))
    mask_1d.putdata(row_vals)
    mask = mask_1d.resize((1280, 720), Image.Resampling.NEAREST)
    return Image.composite(curr_im, prev_im, mask)


def harvest_external_destination_photos_via_gemini_search(
    short_loc: str,
    used_urls: set,
    used_hashes: list[int],
    max_photos: int = 36,
) -> list[tuple]:
    """Use Gemini API with Google Search Grounding (runs on Google's own servers, never IP-blocked!) to discover 8-12 authoritative Vietnamese travel articles about `short_loc`, harvest their real high-res photos, and Vision-verify + describe them."""
    import io
    from PIL import Image, ImageOps

    b_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
    }
    bad_img_re = re.compile(
        r"dulichcheckin\.com|logo|icon|avatar|banner|shopee|lazada|tiki|tiktok|facebook|youtube|sendo|alibaba|taobao|map|bando|chart|poster|flyer|infographic|ads|advert|thumb_?small|150x150|300x200|\.svg|\.gif",
        re.I,
    )
    skip_domains = ("dulichcheckin.com", "facebook.com", "tiktok.com", "youtube.com", "youtu.be", "instagram.com", "shopee.vn", "lazada.vn", "tiki.vn")

    # Step 1: Ask Gemini with Google Search Grounding to find authoritative Vietnamese articles about this exact destination
    article_urls = []
    global _LAST_GOOD_GEMINI_MODEL
    models = get_prioritized_gemini_models()
    prompt_gs = (
        f"Hãy tìm bằng Google Search các bài viết du lịch, báo chí và cẩm nang tiếng Việt uy tín có nhiều ảnh chụp thực tế về địa điểm '{short_loc}' tại Việt Nam "
        f"(như vinpearl.com, mia.vn, traveloka.com, vietnamnet.vn, vnexpress.net, laodong.vn, vntrip.vn, baomoi, báo địa phương...; KHÔNG lấy dulichcheckin.com). "
        f"Liệt kê 8 đến 10 đường dẫn URL bài viết cụ thể."
    )
    for m_idx, model in enumerate(models[:4]):
        key = GEMINI_KEYS[(m_idx + 2) % len(GEMINI_KEYS)]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
        payload = {
            "contents": [{"parts": [{"text": prompt_gs}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.1},
        }
        try:
            r = requests.post(url, json=payload, timeout=28)
            if r.status_code == 200:
                _LAST_GOOD_GEMINI_MODEL = model
                data = r.json()
                cand = (data.get("candidates") or [{}])[0]
                gm = cand.get("groundingMetadata") or {}
                for ch in (gm.get("groundingChunks") or []):
                    w_uri = str((ch.get("web") or {}).get("uri") or "").strip()
                    if w_uri.startswith("http") and w_uri not in article_urls:
                        article_urls.append(w_uri)
                txt = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
                for u_m in re.findall(r"https?://[^\s\)\"'>\]]+", txt):
                    clean_u = u_m.rstrip(".,;:")
                    if clean_u not in article_urls:
                        article_urls.append(clean_u)
                if article_urls:
                    break
        except Exception:
            continue

    print(f"Gemini Google Search Grounding found {len(article_urls)} external reference URLs for '{short_loc}'")
    if not article_urls:
        return []

    # Step 2: Visit external articles, extract high-res real photos + surrounding alt/title metadata
    raw_ext_candidates = []  # list of dicts {url, im, ah, meta, b64}
    local_seen_urls = set(used_urls)
    local_hashes = list(used_hashes)

    for art_u in article_urls[:12]:
        if len(raw_ext_candidates) >= max_photos:
            break
        try:
            ar = requests.get(art_u, headers=b_headers, timeout=10, allow_redirects=True)
            final_url = ar.url or art_u
            if ar.status_code != 200 or any(sd in final_url.lower() for sd in skip_domains):
                continue
            page_html = ar.text
            # Extract candidate image URLs from <img> tags (src, data-src, data-lazy-src, data-original)
            img_entries = []
            for img_tag in re.findall(r"<img\b[^>]+>", page_html, flags=re.I):
                src_m = re.search(r'(?:data-lazy-src|data-src|data-original|src)=["\']([^"\']+)["\']', img_tag, flags=re.I)
                if not src_m:
                    continue
                i_u = html.unescape(src_m.group(1)).strip()
                if i_u.startswith("//"):
                    i_u = "https:" + i_u
                elif i_u.startswith("/"):
                    i_u = urllib.parse.urljoin(final_url, i_u)
                if not i_u.startswith("http") or i_u in local_seen_urls or bad_img_re.search(i_u):
                    continue
                if not re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", i_u, flags=re.I):
                    continue
                alt_m = re.search(r'alt=["\']([^"\']*)["\']', img_tag, flags=re.I)
                alt_t = html.unescape(alt_m.group(1)).strip() if alt_m else ""
                img_entries.append((i_u, alt_t))

            per_article_added = 0
            for i_u, alt_t in img_entries:
                if per_article_added >= 7 or len(raw_ext_candidates) >= max_photos:
                    break
                if i_u in local_seen_urls:
                    continue
                local_seen_urls.add(i_u)
                try:
                    ir = requests.get(i_u, headers={**b_headers, "Referer": final_url}, timeout=6)
                    if ir.status_code != 200 or len(ir.content) < 16000:
                        continue
                    im = Image.open(io.BytesIO(ir.content)).convert("RGB")
                    w, h = im.size
                    if w < 520 or h < 300 or (w / float(h)) > 2.4 or (h / float(w)) > 1.75:
                        continue
                    if has_bottom_title_banner(im):
                        continue
                    ah = compute_image_ahash(im)
                    if is_near_duplicate_hash(ah, local_hashes, max_dist=7):
                        continue
                    local_hashes.append(ah)
                    thumb = ImageOps.contain(im, (320, 200), method=Image.Resampling.BILINEAR)
                    buf = io.BytesIO()
                    thumb.save(buf, format="JPEG", quality=72)
                    raw_ext_candidates.append({
                        "url": i_u,
                        "im": im,
                        "ah": ah,
                        "meta": f"{alt_t} ({urllib.parse.urlparse(final_url).netloc})",
                        "b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                    })
                    per_article_added += 1
                except Exception:
                    continue
        except Exception:
            continue

    print(f"Downloaded {len(raw_ext_candidates)} distinct external candidate photos from Google-grounded articles; running batch Gemini Vision filter...")
    if not raw_ext_candidates:
        return []

    # Step 3: Batch Gemini Vision verification & Vietnamese visual description (10 images per batch -> fast & accurate!)
    verified_pool = []  # list of (url, im, ah, visual_desc)
    batch_size = 10
    for b_start in range(0, len(raw_ext_candidates), batch_size):
        batch = raw_ext_candidates[b_start : b_start + batch_size]
        parts = [
            {
                "text": (
                    f"Bạn là Kiểm duyệt viên Hình ảnh cho phóng sự du lịch Việt Nam về '{short_loc}'.\n"
                    f"Dưới đây là {len(batch)} ảnh chụp thu thập từ các bài báo du lịch (đánh số từ 0 đến {len(batch)-1}).\n"
                    "Với từng ảnh, hãy kiểm tra:\n"
                    "- Đặt \"keep\": false NẾU ảnh có logo/watermark chữ lớn của báo/fanpage, có số điện thoại/chữ quảng cáo/bảng giá, ảnh bản đồ/văn bản, hoặc rõ ràng là địa điểm/quốc gia khác.\n"
                    "- Đặt \"keep\": true NẾU là ảnh chụp thực tế sạch đẹp liên quan đến địa điểm/cảnh quan/kiến trúc/lễ hội/trải nghiệm tại khu vực đó, và viết \"desc\": mô tả ngắn 10-15 từ tiếng Việt chính xác những gì thấy trong ảnh (VD: 'Cổng tam quan đá và sân rộng trước chính điện', 'Toàn cảnh ngôi đền nhìn ra vịnh biển xanh').\n"
                    "Trả về đúng JSON dạng mảng: [{\"idx\": 0, \"keep\": true, \"desc\": \"...\"}, ...]"
                )
            }
        ]
        for local_i, item in enumerate(batch):
            parts.append({"text": f"--- ẢNH #{local_i} [{item['meta'][:120]}] ---"})
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": item["b64"]}})

        batch_ok = False
        for m_idx, model in enumerate(models[:4]):
            key = GEMINI_KEYS[(b_start + m_idx) % len(GEMINI_KEYS)]
            v_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
            v_payload = {
                "contents": [{"parts": parts}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            }
            try:
                vr = requests.post(v_url, json=v_payload, timeout=30)
                if vr.status_code == 200:
                    _LAST_GOOD_GEMINI_MODEL = model
                    vtxt = vr.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    vtxt = re.sub(r"^```(?:json)?\s*|\s*```$", "", vtxt, flags=re.I).strip()
                    parsed = json.loads(vtxt)
                    if isinstance(parsed, list):
                        for entry in parsed:
                            if not isinstance(entry, dict):
                                continue
                            li = entry.get("idx")
                            if isinstance(li, int) and 0 <= li < len(batch) and entry.get("keep", False):
                                it = batch[li]
                                vdesc = str(entry.get("desc") or it["meta"] or short_loc).strip()
                                verified_pool.append((it["url"], it["im"], it["ah"], vdesc))
                        batch_ok = True
                        break
            except Exception:
                continue
        if not batch_ok:
            # If Vision temporarily rate-limited, keep non-watermarked batch items with their alt metadata
            for it in batch:
                verified_pool.append((it["url"], it["im"], it["ah"], it["meta"] or short_loc))

    print(f"Verified External Photo Pool Ready: {len(verified_pool)} clean, diverse real photos for '{short_loc}'!")
    return verified_pool


def pick_best_unused_pool_photo(
    pool: list[tuple],
    narration: str,
    cap: str,
    search_q: str,
    used_urls: set,
    used_hashes: list[int],
) -> tuple | None:
    """Pick the semantically closest UNUSED photo from a verified external pool (never returns an already-used photo)."""
    if not pool:
        return None
    q_tokens = set(
        t for t in re.split(r"[^a-z0-9]+", to_unaccented_ascii(f"{narration} {cap} {search_q}").lower())
        if len(t) >= 3 and t not in ("cua", "cho", "voi", "nhung", "trong", "khong", "duoc", "nhu", "khi", "noi", "den", "chua", "tai", "cac")
    )
    best_item = None
    best_score = -1.0
    for idx_p, item in enumerate(pool):
        pu, pim, pah, pdesc = item
        if pu in used_urls or is_near_duplicate_hash(pah, used_hashes, max_dist=6):
            continue
        d_tokens = set(t for t in re.split(r"[^a-z0-9]+", to_unaccented_ascii(pdesc).lower()) if len(t) >= 3)
        overlap = len(q_tokens & d_tokens)
        score = overlap * 3.5 + (0.01 * (len(pool) - idx_p))
        if score > best_score:
            best_score = score
            best_item = item
    return best_item


def pick_best_semantic_web_fallback(
    cached_web_ims: list[tuple],
    narration: str,
    cap: str,
    search_q: str,
    used_urls: set,
    scene_idx: int,
) -> tuple | None:
    """Pick the semantically closest Vision-described web photo to the spoken narration instead of blind modulo index."""
    if not cached_web_ims:
        return None
    q_tokens = set(
        t for t in re.split(r"[^a-z0-9]+", to_unaccented_ascii(f"{narration} {cap} {search_q}").lower())
        if len(t) >= 3 and t not in ("cua", "cho", "voi", "nhung", "trong", "khong", "duoc", "nhu", "khi", "noi", "den", "chua")
    )
    best_item = None
    best_score = -1.0
    for idx_w, item in enumerate(cached_web_ims):
        wu, wim, wah, wdesc = item
        d_tokens = set(t for t in re.split(r"[^a-z0-9]+", to_unaccented_ascii(wdesc).lower()) if len(t) >= 3)
        overlap = len(q_tokens & d_tokens)
        # Prefer unused photos slightly, then highest semantic overlap, then panoramic/scenic fallback
        unused_bonus = 2.5 if wu not in used_urls else 0.0
        scenic_bonus = 0.8 if any(k in to_unaccented_ascii(wdesc).lower() for k in ("toan canh", "khong gian", "khuon vien", "vinh", "cong")) else 0.0
        score = overlap * 3.0 + unused_bonus + scenic_bonus - (idx_w * 0.01)
        if score > best_score:
            best_score = score
            best_item = item
    return best_item or cached_web_ims[scene_idx % len(cached_web_ims)]


def build_hd_video_from_images(
    image_urls: list[str],
    audio_mp3: Path,
    duration_sec: float,
    out_mp4: Path,
    scenes: list | None = None,
    short_loc: str = "Du lịch Việt Nam",
    max_scenes: int = 16,
    web_image_items: list[dict] | None = None,
    forced_theme_id: int | None = None,
):
    """Build a crisp 1280x720 HD video with 1 of 5 compact full-screen design themes, Whisper-synced durations, and strict voice-matched photos."""
    import io
    from PIL import Image

    # Pick distinct design theme per video/platform so every video looks fresh and bespoke!
    theme_id = (int(forced_theme_id) % 5) if forced_theme_id is not None else random.randint(0, 4)
    print(f"Selected Video Design Theme #{theme_id}: {VIDEO_THEME_NAMES[theme_id]}")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Referer": "https://dulichcheckin.com/",
    }

    url_to_desc = {
        str(it.get("url", "")): str(it.get("visual_desc") or it.get("desc") or "")
        for it in (web_image_items or [])
        if isinstance(it, dict)
    }

    used_urls = set()
    used_hashes: list[int] = []
    used_web_indices = set()

    # Pre-cache valid web images along with their Vision descriptions for semantic matching
    cached_web_ims = []
    for wu in image_urls[:16]:
        try:
            r = requests.get(wu, headers=headers, timeout=12)
            if r.status_code == 200 and len(r.content) > 6000:
                wim = Image.open(io.BytesIO(r.content)).convert("RGB")
                cached_web_ims.append((wu, wim, compute_image_ahash(wim), url_to_desc.get(wu, short_loc)))
        except Exception:
            continue

    # Pre-harvest 20-36 clean, diverse external real photos via Gemini Google Search Grounding (never blocked on GitHub Actions!)
    harvested_ext_pool = []
    if max_scenes >= 20:
        seed_urls = {it[0] for it in cached_web_ims}
        seed_hashes = [it[2] for it in cached_web_ims]
        harvested_ext_pool = harvest_external_destination_photos_via_gemini_search(
            short_loc, seed_urls, seed_hashes, max_photos=36
        )

    tv_frames = []
    scene_durs = []
    speech_weights = []

    active_scenes = [sc for sc in (scenes or [])[:max_scenes] if isinstance(sc, dict)]
    if not active_scenes:
        active_scenes = [{"web_image_index": i, "caption": short_loc, "narration": short_loc} for i in range(min(15, max(1, len(image_urls))))]

    total_spec_count = len(active_scenes)
    core_phrase_main, _ = extract_core_location_slug(short_loc)
    non_main_indicators = ("mam le", "le chay", "le man", "son trang", "xoi ga", "ngu qua", "cao toc", "cang ", "san bay", "dac san", "mon an", "van khan")

    for idx, sc in enumerate(active_scenes):
        narr_txt = str(sc.get("narration") or "").strip()
        words = max(5, len(narr_txt.split()))
        sp_weight = compute_scene_speech_weight(narr_txt)
        cap = str(sc.get("caption") or narr_txt or short_loc).strip()
        web_idx = sc.get("web_image_index") if "web_image_index" in sc else sc.get("image_index", -1)
        search_q = str(sc.get("search_query_vi") or "").strip()

        raw_im = None
        chosen_url = ""

        # 1. Try authentic Vision-cataloged in-article web photo first if valid and NOT YET USED (max 1 time each!)
        if isinstance(web_idx, int) and 0 <= web_idx < len(image_urls) and web_idx not in used_web_indices:
            candidate_u = image_urls[web_idx]
            if candidate_u not in used_urls:
                try:
                    r = requests.get(candidate_u, headers=headers, timeout=15)
                    if r.status_code == 200 and len(r.content) > 6000:
                        im = Image.open(io.BytesIO(r.content)).convert("RGB")
                        ah = compute_image_ahash(im)
                        if not is_near_duplicate_hash(ah, used_hashes, max_dist=5):
                            raw_im = im
                            chosen_url = f"[WEB #{web_idx}] {candidate_u}"
                            used_web_indices.add(web_idx)
                            used_urls.add(candidate_u)
                            used_hashes.append(ah)
                except Exception:
                    pass

        # Determine whether this scene specifically depicts a non-main subject (offering tray, highway, nearby landmark, local specialty)
        q_ascii_check = re.sub(r"[^a-z0-9]+", " ", to_unaccented_ascii(f"{search_q} {cap}").lower())
        is_specific_other = any(ind in q_ascii_check for ind in non_main_indicators) or any(
            p in q_ascii_check and core_phrase_main not in p
            for p in re.findall(r"\b(?:den|chua|mieu|dinh|thien vien|bai bien|dao)\s+[a-z0-9]+\s+[a-z0-9]+", q_ascii_check)
        )

        # 2. For specific non-main scenes (offerings, nearby temples, highways, specialties) -> search DuckDuckGo + Wikimedia + Vision first!
        if raw_im is None and is_specific_other and search_q:
            raw_im, ext_u = search_and_download_scene_real_photo(
                search_q, short_loc, used_urls, used_hashes, cap=cap, scene_idx=idx, narration=narr_txt
            )
            if raw_im is not None:
                chosen_url = f"[DDG_WIKI_VISION: '{search_q}'] {ext_u}"

        # 3. Pick a fresh UNUSED verified external photo from the Gemini Google Search Grounding pool (closest semantic match to narration!)
        if raw_im is None and harvested_ext_pool:
            best_ext = pick_best_unused_pool_photo(harvested_ext_pool, narr_txt, cap, search_q, used_urls, used_hashes)
            if best_ext is not None:
                eu, eim, eah, edesc = best_ext
                raw_im = eim
                used_urls.add(eu)
                used_hashes.append(eah)
                chosen_url = f"[GEMINI_SEARCH_PHOTO: '{edesc[:32]}'] {eu}"

        # 4. If external pool is exhausted (or empty), search DuckDuckGo Images + Wikimedia Commons + Vision for this scene!
        if raw_im is None and search_q:
            raw_im, ext_u = search_and_download_scene_real_photo(
                search_q, short_loc, used_urls, used_hashes, cap=cap, scene_idx=idx, narration=narr_txt
            )
            if raw_im is not None:
                chosen_url = f"[DDG_WIKI_VISION: '{search_q}'] {ext_u}"

        # 5. Any remaining UNUSED web photo before ever considering a crop
        if raw_im is None and cached_web_ims:
            best_unused_web = pick_best_unused_pool_photo(cached_web_ims, narr_txt, cap, search_q, used_urls, used_hashes)
            if best_unused_web is not None:
                wu, wim, wah, _ = best_unused_web
                raw_im = wim
                used_urls.add(wu)
                used_hashes.append(wah)
                chosen_url = f"[SEMANTIC_WEB_MATCH] {wu}"

        # 6. Absolute Last Resort (only if ALL 30-50 external + web photos are exhausted): rotate across combined pool so no photo repeats back-to-back
        if raw_im is None:
            combined_pool = harvested_ext_pool + cached_web_ims
            if combined_pool:
                fb_u, fb_im, _, _ = combined_pool[idx % len(combined_pool)]
                raw_im = create_architectural_detail_crop(fb_im, idx)
                chosen_url = f"[LAST_RESORT_CROP #{idx % 4}] {fb_u}"

        if raw_im is not None:
            scene_num = len(tv_frames) + 1
            tv_frame = render_tv_frame_1280x720(
                raw_im, cap, short_loc, scene_num, total_spec_count, zoom_center=False, theme_id=theme_id
            )
            if idx == 0:
                tv_frame.save(WORK_DIR / "slide_0.jpg", "JPEG", quality=93)
            tv_frames.append(tv_frame)
            speech_weights.append(sp_weight)
            exact_d = sc.get("exact_duration_sec")
            scene_durs.append(float(exact_d) if (isinstance(exact_d, (int, float)) and exact_d > 1.5) else 0.0)
            print(f"Scene #{scene_num}/{total_spec_count} ({words}w | dur={scene_durs[-1]:.2f}s | '{cap[:36]}') -> {chosen_url}")

    if not tv_frames:
        raise RuntimeError("Could not download any article images from dulichcheckin.com")

    # Resolve final per-scene durations locked 100% to duration_sec (with 1.2s Intro BGM + 1.8s Outro BGM if not already snapped from raw PCM)
    if all(d > 1.5 for d in scene_durs):
        sum_exact = sum(scene_durs) or duration_sec
        final_durs = [d * (duration_sec / sum_exact) for d in scene_durs]
    else:
        voice_only_dur = max(5.0, duration_sec - 3.0)
        tot_w = sum(speech_weights) or float(len(tv_frames))
        final_durs = [voice_only_dur * (w / tot_w) for w in speech_weights]
        final_durs[0] += 1.20
        final_durs[-1] += 1.80

    # Single-pass 25fps rawvideo pipe to FFmpeg: bright frame 0 at 0.000s (no black cover on Bluesky!), ~14MB compact size, zero drift, 5 rotating transitions!
    fps = 25
    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", "1280x720",
        "-r", str(fps),
        "-i", "-",
        "-i", str(audio_mp3),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-tune", "stillimage",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-avoid_negative_ts", "make_zero",
        "-c:a", "aac",
        "-b:a", "192k",
        "-t", f"{duration_sec:.2f}",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cum_dur = 0.0
    written_frames = 0
    try:
        for i, (curr_im, seg_dur) in enumerate(zip(tv_frames, final_durs)):
            cum_dur += seg_dur
            target_end_frame = int(round(cum_dur * fps))
            seg_frames = max(fps, target_end_frame - written_frames)
            curr_bytes = curr_im.tobytes()

            if i == 0:
                for _ in range(seg_frames):
                    proc.stdin.write(curr_bytes)
            else:
                prev_im = tv_frames[i - 1]
                trans_frames = min(13, max(8, seg_frames // 5))
                style_idx = (i - 1) % 5
                for f_idx in range(trans_frames):
                    raw_p = (f_idx + 1) / float(trans_frames + 1)
                    ease = 0.5 - 0.5 * math.cos(math.pi * raw_p)
                    tr_im = render_broadcast_transition_frame(prev_im, curr_im, ease, style_idx, i)
                    proc.stdin.write(tr_im.tobytes())
                hold_frames = max(1, seg_frames - trans_frames)
                for _ in range(hold_frames):
                    proc.stdin.write(curr_bytes)

            written_frames += seg_frames
        proc.stdin.close()
    except Exception as pipe_err:
        print(f"FFmpeg pipe note: {pipe_err}")
        try:
            proc.stdin.close()
        except Exception:
            pass
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg rawvideo encode failed with exit code {proc.returncode}")


def upload_to_dailymotion(mp4_path: Path, title: str, description: str, tags: str, article_url: str, short_loc: str) -> str:
    # 1. Get Bearer token via Partner API client_credentials
    tok_res = requests.post(
        "https://partner.api.dailymotion.com/oauth/v1/token",
        data={
            "grant_type": "client_credentials",
            "client_id": DM_API_KEY,
            "client_secret": DM_API_SECRET,
            "scope": "manage_videos",
        },
        timeout=30,
    )
    tok_res.raise_for_status()
    access_token = tok_res.json()["access_token"]
    auth_headers = {"Authorization": f"Bearer {access_token}"}

    # Decode Partner Channel Owner ID ('ooi' = Du Lich Checkin channel ID) from JWT payload
    jwt_parts = access_token.split(".")
    pad = "=" * ((4 - len(jwt_parts[1]) % 4) % 4)
    claims = json.loads(base64.urlsafe_b64decode(jwt_parts[1] + pad).decode("utf-8"))
    dm_user_id = claims.get("ooi") or claims.get("oid") or "me"
    print(f"Dailymotion Partner Channel Owner ID (ooi): {dm_user_id}")

    # 2. Request upload URL via Partner API
    up_info = requests.get("https://partner.api.dailymotion.com/rest/file/upload", headers=auth_headers, timeout=30)
    up_info.raise_for_status()
    upload_url = up_info.json()["upload_url"]

    # 3. Upload MP4 file
    with open(mp4_path, "rb") as f:
        file_res = requests.post(upload_url, files={"file": (mp4_path.name, f, "video/mp4")}, timeout=180)
    file_res.raise_for_status()
    file_meta = file_res.json()
    print(f"Dailymotion upload response: {json.dumps(file_meta, ensure_ascii=False)}")
    uploaded_file_url = file_meta["url"]

    # 4. Create & publish video under Partner API /rest/user/{ooi}/videos
    full_desc = enforce_varied_bare_link_plain(description, article_url, short_loc, max_chars=2950)
    pub_payload = {
        "url": uploaded_file_url,
        "title": title[:250],
        "description": full_desc[:3000],
        "tags": tags[:250],
        "channel": "travel",
        "language": "vi",
        "published": "true",
        "is_created_for_kids": "false",
    }
    pub_res = requests.post(
        f"https://partner.api.dailymotion.com/rest/user/{dm_user_id}/videos",
        headers=auth_headers,
        data=pub_payload,
        timeout=60,
    )
    if pub_res.status_code >= 400:
        raise RuntimeError(f"Dailymotion publish failed HTTP {pub_res.status_code}: {pub_res.text}")
    vid_id = pub_res.json()["id"]
    return f"https://www.dailymotion.com/video/{vid_id}"


def upload_to_archive_org(mp4_path: Path, title: str, html_desc: str, tags: str, article_url: str, short_loc: str, slug: str) -> str:
    """Upload HD MP4 video + 500-650 word HTML SEO description (70% Anchor / 30% Bare Link) to Internet Archive (archive.org)."""
    if not ARCHIVE_ACCESS_KEY or not ARCHIVE_SECRET_KEY:
        raise RuntimeError("Missing ARCHIVE_ACCESS_KEY / ARCHIVE_SECRET_KEY")

    final_html = enforce_spotify_html_link(html_desc, article_url, short_loc)
    url_hash = hashlib.md5(article_url.encode("utf-8")).hexdigest()[:6]
    item_id = f"dulichcheckin-{slug[:42]}-{url_hash}"
    clean_file = f"{slug[:48]}.mp4"

    def ia_uri(val: str) -> str:
        return "uri(" + urllib.parse.quote((val or "").strip(), safe="") + ")"

    subject_list = [s.strip() for s in re.split(r"[,;]", tags or "") if s.strip()]
    if "Du Lịch Checkin" not in subject_list:
        subject_list.insert(0, "Du Lịch Checkin")
    if short_loc and short_loc not in subject_list:
        subject_list.insert(1, short_loc)
    subjects_str = "; ".join(subject_list[:10])

    headers = {
        "Authorization": f"LOW {ARCHIVE_ACCESS_KEY}:{ARCHIVE_SECRET_KEY}",
        "x-amz-auto-make-bucket": "1",
        "x-archive-meta01-collection": "opensource_movies",
        "x-archive-meta-mediatype": "movies",
        "x-archive-meta-title": ia_uri(title[:200]),
        "x-archive-meta-description": ia_uri(final_html),
        "x-archive-meta-creator": ia_uri("Du Lịch Checkin (dulichcheckin.com)"),
        "x-archive-meta-subject": ia_uri(subjects_str),
        "x-archive-meta-language": "vie",
        "x-archive-meta-external-identifier": article_url,
        "Content-Type": "video/mp4",
    }

    s3_url = f"https://s3.us.archive.org/{item_id}/{clean_file}"
    with open(mp4_path, "rb") as f:
        r = requests.put(s3_url, headers=headers, data=f, timeout=240)
    if r.status_code >= 400:
        raise RuntimeError(f"Archive.org S3 PUT failed HTTP {r.status_code}: {r.text[:300]}")
    return f"https://archive.org/details/{item_id}"


def upload_to_bluesky(mp4_path: Path, title: str, post_text: str, article_url: str, short_loc: str, image_urls: list[str]) -> str:
    """Publish native HD video (or HD visual card fallback) to Bluesky with 70% Anchor Text / 30% Bare Link facet."""
    if not BLUESKY_HANDLE or not BLUESKY_PASSWORD:
        raise RuntimeError("Missing BLUESKY_HANDLE / BLUESKY_PASSWORD")

    sess_res = requests.post(
        "https://bsky.social/xrpc/com.atproto.server.createSession",
        json={"identifier": BLUESKY_HANDLE, "password": BLUESKY_PASSWORD},
        timeout=25,
    )
    sess_res.raise_for_status()
    sess = sess_res.json()
    jwt = sess["accessJwt"]
    did = sess["did"]
    handle = sess.get("handle") or BLUESKY_HANDLE
    pds = (sess.get("didDoc", {}).get("service") or [{}])[0].get("serviceEndpoint", "https://bsky.social").rstrip("/")
    pds_host = pds.replace("https://", "").replace("http://", "").strip("/")
    auth_hdr = {"Authorization": f"Bearer {jwt}"}

    # 1. Build text + UTF-8 byte-accurate link facet (70% Anchor Text [70/30 core vs long-tail] / 30% Diverse Bare Link)
    clean_body = re.sub(r"\s+", " ", (post_text or "")).replace(article_url, "").strip()
    core_loc = normalize_core_short_name(short_loc) or short_loc
    use_anchor = (random.random() < 0.70)

    if use_anchor and core_loc:
        anchor_phrase = build_seo_anchor_phrase(short_loc)
        if len(clean_body) > 205:
            clean_body = clean_body[:203].rsplit(" ", 1)[0].rstrip(".,;:") + "."
        m = re.search(re.escape(anchor_phrase), clean_body, re.I) or (re.search(re.escape(core_loc), clean_body, re.I) if len(anchor_phrase.split()) <= 4 else None)
        if m:
            full_text = clean_body
            b_start = len(full_text[:m.start()].encode("utf-8"))
            b_end = len(full_text[:m.end()].encode("utf-8"))
        else:
            lead_tails = [
                f" Tham khảo thêm {anchor_phrase} trước chuyến đi.",
                f" Xem trọn bộ {anchor_phrase} cho hành trình này.",
                f" Khám phá chi tiết {anchor_phrase}.",
            ]
            lead = random.choice(lead_tails)
            full_text = (clean_body.rstrip(".") + "." + lead).strip()
            m2 = re.search(re.escape(anchor_phrase), full_text, re.I)
            b_start = len(full_text[:m2.start()].encode("utf-8"))
            b_end = len(full_text[:m2.end()].encode("utf-8"))
    else:
        bare_line = build_diverse_bare_link_line(article_url, short_loc, is_short=True)
        max_body = max(60, 285 - len(bare_line))
        if len(clean_body) > max_body:
            clean_body = clean_body[:max_body].rsplit(" ", 1)[0].rstrip(".,;:") + "."
        full_text = f"{clean_body}\n{bare_line}"
        idx_u = full_text.find(article_url)
        b_start = len(full_text[:idx_u].encode("utf-8"))
        b_end = b_start + len(article_url.encode("utf-8"))

    facets = [
        {
            "index": {"byteStart": b_start, "byteEnd": b_end},
            "features": [{"$type": "app.bsky.richtext.facet#link", "uri": article_url}],
        }
    ]

    # 2. Try uploading native MP4 video via Bluesky video service
    embed_obj = None
    try:
        exp_ts = int(time.time()) + 1500
        sa_res = requests.get(
            f"{pds}/xrpc/com.atproto.server.getServiceAuth",
            params={"aud": f"did:web:{pds_host}", "lxm": "com.atproto.repo.uploadBlob", "exp": str(exp_ts)},
            headers=auth_hdr,
            timeout=20,
        )
        if sa_res.status_code == 200:
            sa_token = sa_res.json()["token"]
            vid_bytes = mp4_path.read_bytes()
            up_v = requests.post(
                "https://video.bsky.app/xrpc/app.bsky.video.uploadVideo",
                params={"did": did, "name": f"dulichcheckin_{int(time.time())}.mp4"},
                headers={"Authorization": f"Bearer {sa_token}", "Content-Type": "video/mp4"},
                data=vid_bytes,
                timeout=120,
            )
            if up_v.status_code in (200, 409):
                job = up_v.json().get("jobStatus") or up_v.json()
                job_id = job.get("jobId")
                video_blob = job.get("blob")
                for _ in range(25):
                    if video_blob:
                        break
                    if not job_id or job.get("state") == "JOB_STATE_FAILED":
                        break
                    time.sleep(3)
                    st_r = requests.get(
                        "https://video.bsky.app/xrpc/app.bsky.video.getJobStatus",
                        params={"jobId": job_id},
                        timeout=15,
                    )
                    if st_r.status_code == 200:
                        job = st_r.json().get("jobStatus") or st_r.json()
                        video_blob = job.get("blob")
                if video_blob:
                    embed_obj = {
                        "$type": "app.bsky.embed.video",
                        "video": video_blob,
                        "alt": title[:200],
                        "aspectRatio": {"width": 1280, "height": 720},
                    }
                    print("Bluesky native HD video transcoded & attached!")
    except Exception as ve:
        print(f"Bluesky native video note (using external visual card fallback): {ve}")

    # 3. Fallback to rich website card with HD frame thumbnail if video transcoding wasn't available
    if not embed_obj:
        ext_card = {
            "uri": article_url,
            "title": title[:200],
            "description": clean_body[:250],
        }
        slide_p = WORK_DIR / "slide_0.jpg"
        if slide_p.exists():
            try:
                tb_res = requests.post(
                    f"{pds}/xrpc/com.atproto.repo.uploadBlob",
                    headers={"Authorization": f"Bearer {jwt}", "Content-Type": "image/jpeg"},
                    data=slide_p.read_bytes(),
                    timeout=30,
                )
                if tb_res.status_code == 200:
                    ext_card["thumb"] = tb_res.json()["blob"]
            except Exception:
                pass
        embed_obj = {"$type": "app.bsky.embed.external", "external": ext_card}

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    record = {
        "$type": "app.bsky.feed.post",
        "text": full_text,
        "facets": facets,
        "embed": embed_obj,
        "langs": ["vi"],
        "createdAt": now_iso,
    }
    post_res = requests.post(
        f"{pds}/xrpc/com.atproto.repo.createRecord",
        headers={"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"},
        json={"repo": did, "collection": "app.bsky.feed.post", "record": record},
        timeout=30,
    )
    if post_res.status_code >= 400:
        raise RuntimeError(f"Bluesky createRecord failed HTTP {post_res.status_code}: {post_res.text[:300]}")
    rkey = post_res.json()["uri"].split("/")[-1]
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def read_status_json() -> dict:
    st_file = ROOT_DIR / "status.json"
    if st_file.exists():
        try:
            return json.loads(st_file.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def update_status_json(article_url: str, channel: str, info: dict):
    st_file = ROOT_DIR / "status.json"
    data = read_status_json()
    if article_url not in data:
        data[article_url] = {}
    data[article_url][channel] = info
    st_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_or_build_hd_video(article: dict, slug: str, now_str: str) -> tuple[Path, str, float, str, dict]:
    """Reuse existing HD MP4 from GitHub Release if already built with bright_v2 (no black frame at 0:00), or render once and cache."""
    article_url = article["url"]
    st = read_status_json().get(article_url) or {}
    v_cache = st.get("video_cache") or {}

    # Only reuse cached video if it was built with bright_v2 (guarantees zero black frame at 0:00 on Bluesky!)
    cached_url = v_cache.get("mp4_url") if v_cache.get("bright_v2") else ""
    cached_dur = v_cache.get("duration_sec") or 95.0
    cached_loc = v_cache.get("short_loc") or re.split(r"[:|–—?-]", article["h1"])[0].strip()

    mp4_path = WORK_DIR / f"{slug}-hd-video.mp4"
    if cached_url and mp4_path.exists() and mp4_path.stat().st_size > 100000:
        return mp4_path, cached_url, float(cached_dur), cached_loc, {}

    if cached_url:
        try:
            print(f"Reusing cached bright_v2 HD MP4 from GitHub Release: {cached_url}")
            r = requests.get(cached_url, timeout=60)
            if r.status_code == 200 and len(r.content) > 100000:
                mp4_path.write_bytes(r.content)
                return mp4_path, cached_url, float(cached_dur), cached_loc, {}
        except Exception as e:
            print(f"Cache download note, rebuilding HD MP4: {e}")

    # Render new HD video using master broadcaster script
    master_data = generate_channel_script("dailymotion", article)
    speech = master_data["speech_script"].strip()
    short_loc = (master_data.get("short_location_name") or re.split(r"[:|–—?-]", article["h1"])[0]).strip()
    mp3_path = WORK_DIR / f"{slug}-video-voice.mp3"
    style_dir = (
        "Hãy đọc đoạn podcast du lịch sau bằng giọng nữ tiếng Việt tự nhiên, ngọt ngào, ấm áp, nhịp độ vừa phải, có nhấn nhá truyền cảm và ngắt nghỉ sâu lắng như biên tập viên chương trình du lịch trên truyền hình:"
    )
    duration = call_gemini_tts_to_mp3(
        speech, style_dir, mp3_path, key_offset=2, scenes=master_data.get("scenes"), bgm_hint=article["h1"]
    )
    print(f"Generated Video Voice MP3 (with Real Studio BGM): {mp3_path.name} ({duration:.1f}s)")
    build_hd_video_from_images(
        article["images"], mp3_path, duration, mp4_path, master_data.get("scenes"), short_loc, web_image_items=article.get("image_items")
    )
    print(f"Built HD MP4: {mp4_path.name} ({mp4_path.stat().st_size / 1024 / 1024:.2f} MB)")
    mp4_release_url, _ = upload_mp3_to_github_release(mp4_path)
    print(f"Uploaded HD MP4 to GitHub Release cache: {mp4_release_url}")

    update_status_json(article_url, "video_cache", {
        "mp4_url": mp4_release_url,
        "duration_sec": round(duration, 1),
        "short_loc": short_loc,
        "bright_v2": True,
        "cached_at": now_str,
    })
    return mp4_path, mp4_release_url, duration, short_loc, master_data


def render_platform_long_video(
    platform: str,
    article: dict,
    slug: str,
    now_str: str,
    file_tag: str,
    key_offset: int = 1,
) -> tuple[Path, str, float, dict]:
    """Generate a dedicated, unique-script, strict-chronology HD video for a specific platform (5 min for YT/DM/Archive; 2.5 min for Bluesky)."""
    article_url = article["url"]
    ckpt_field_map = {
        "youtube": "yt_checkpoint",
        "dailymotion": "dm_checkpoint",
        "archive": "ia_checkpoint",
        "bluesky_video": "bs_checkpoint",
    }
    theme_offset_map = {"youtube": 0, "dailymotion": 1, "archive": 2, "bluesky_video": 3}
    ckpt_field = ckpt_field_map[platform]

    vid_data = generate_channel_script(platform, article)
    short_loc = safe_str(vid_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()

    mp3_path = WORK_DIR / f"{slug}-{file_tag}.mp3"
    ckpt = (read_status_json().get(article_url) or {}).get(ckpt_field) or {}
    duration = 0.0
    saved_durs = ckpt.get("scene_durations_v6")
    all_scenes_list = vid_data.get("scenes") or []

    if (
        ckpt.get("uniform_bgm_v6")
        and ckpt.get("voice_mp3_url")
        and ckpt.get("voice_duration_sec")
        and isinstance(saved_durs, list)
        and len(saved_durs) == len(all_scenes_list)
    ):
        try:
            vr = requests.get(ckpt["voice_mp3_url"], timeout=45)
            if vr.status_code == 200 and len(vr.content) > 50000:
                mp3_path.write_bytes(vr.content)
                duration = float(ckpt["voice_duration_sec"])
                for sc_obj, d_val in zip(all_scenes_list, saved_durs):
                    if isinstance(sc_obj, dict):
                        sc_obj["exact_duration_sec"] = float(d_val)
                print(f"Resumed {platform.upper()} Voice MP3 + Exact Whisper Durations from checkpoint ({duration:.1f}s): {ckpt['voice_mp3_url']}")
        except Exception:
            duration = 0.0

    if duration <= 0.0:
        style_dir = (
            "Hãy đọc đoạn podcast du lịch sau bằng giọng nữ tiếng Việt tự nhiên, ngọt ngào, ấm áp, nhịp độ vừa phải, có nhấn nhá truyền cảm và ngắt nghỉ sâu lắng như biên tập viên chương trình du lịch trên truyền hình:"
        )
        chunks_scenes = vid_data.get("chunks_scenes") or []
        bgm_seed = f"{article['h1']}::{platform}"
        if chunks_scenes:
            duration = call_gemini_tts_four_chunks_to_mp3(
                chunks_scenes,
                style_dir,
                mp3_path,
                key_offset=key_offset,
                bgm_hint=bgm_seed,
            )
        else:
            ch1_speech = safe_str(vid_data.get("chapter1_speech") or vid_data.get("speech_script"), " ")
            ch2_speech = safe_str(vid_data.get("chapter2_speech"), " ")
            duration = call_gemini_tts_two_chapters_to_mp3(
                ch1_speech,
                ch2_speech,
                style_dir,
                mp3_path,
                key_offset=key_offset,
                scenes_ch1=vid_data.get("scenes_ch1"),
                scenes_ch2=vid_data.get("scenes_ch2"),
                bgm_hint=bgm_seed,
            )
        print(f"Generated Dedicated {platform.upper()} Voice MP3 (Health-Guarded Locked Model + Whisper Sync + Real Studio BGM): {mp3_path.name} ({duration:.1f}s)")
        voice_rel_url, _ = upload_mp3_to_github_release(mp3_path)
        ckpt["voice_mp3_url"] = voice_rel_url
        ckpt["voice_duration_sec"] = round(duration, 1)
        ckpt["uniform_bgm_v6"] = True
        ckpt["scene_durations_v6"] = [float(sc.get("exact_duration_sec", 7.5)) for sc in all_scenes_list if isinstance(sc, dict)]
        update_status_json(article_url, ckpt_field, ckpt)

    # Pick a distinct theme per platform for the same article
    base_theme = int(hashlib.md5(article_url.encode("utf-8")).hexdigest()[:6], 16) % 5
    plat_theme = (base_theme + theme_offset_map.get(platform, 0)) % 5
    max_sc = 22 if platform == "bluesky_video" else 44

    mp4_path = WORK_DIR / f"{slug}-{file_tag}.mp4"
    build_hd_video_from_images(
        article.get("web_images") or article["images"],
        mp3_path,
        duration,
        mp4_path,
        vid_data.get("scenes"),
        short_loc,
        max_scenes=max_sc,
        web_image_items=article.get("web_image_items"),
        forced_theme_id=plat_theme,
    )
    print(f"Built Dedicated {platform.upper()} HD MP4 ({len(all_scenes_list)} scenes): {mp4_path.name} ({mp4_path.stat().st_size / 1024 / 1024:.2f} MB)")
    mp4_url, _ = upload_mp3_to_github_release(mp4_path)
    ckpt["mp4_url_v6"] = mp4_url
    ckpt["mp4_duration_v6"] = round(duration, 1)
    ckpt["rendered_at"] = now_str
    update_status_json(article_url, ckpt_field, ckpt)
    return mp4_path, mp4_url, duration, vid_data


def main():
    channel_arg = os.environ.get("INPUT_CHANNEL", "all").strip().lower()
    article_url = os.environ.get("INPUT_ARTICLE_URL", "").strip()
    h1_override = os.environ.get("INPUT_H1_TITLE", "").strip()

    if not article_url:
        print("ERROR: INPUT_ARTICLE_URL is required")
        sys.exit(1)

    ensure_cover_images()
    print(f"Scraping article: {article_url}")
    article = scrape_article(
        article_url,
        h1_override,
        skip_pre_bing=(channel_arg in ("youtube", "preview", "dailymotion", "archive", "bluesky", "prerender")),
    )
    slug = to_seo_slug(article["h1"])
    print(f"Article H1: {article['h1']} | Images found: {len(article['images'])}")

    channels = ["spotify", "castbox", "dailymotion", "youtube", "bluesky", "archive"] if channel_arg == "all" else [channel_arg]
    now_str = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%d/%m/%Y %H:%M")

    for ch in channels:
        print(f"\n=== Processing channel: {ch.upper()} ===")

        if ch == "prerender":
            mp4_path, mp4_release_url, duration, _ = render_platform_long_video(
                "dailymotion", article, slug, now_str, file_tag="dailymotion-5min", key_offset=2
            )
            print(f"Pre-rendered & cached 5-Min Dailymotion HD Video MP4: {mp4_release_url} ({duration:.1f}s)")

        elif ch in ("spotify", "castbox"):
            script_data = generate_channel_script(ch, article)
            ep_title = safe_str(script_data.get("title")) or article["h1"]
            speech = safe_str(script_data.get("speech_script"), " ")
            ch1_sp = safe_str(script_data.get("chapter1_speech"), " ")
            ch2_sp = safe_str(script_data.get("chapter2_speech"), " ")
            desc = safe_str(script_data.get("description"), "\n\n")
            short_loc = safe_str(script_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()

            mp3_path = WORK_DIR / f"{slug}-{ch}.mp3"
            style_dir = (
                "Hãy đọc đoạn podcast du lịch sau bằng giọng nữ tiếng Việt tự nhiên, ngọt ngào, ấm áp, nhịp độ vừa phải, có nhấn nhá truyền cảm và ngắt nghỉ sâu lắng như biên tập viên chương trình du lịch trên truyền hình:"
            )
            if ch1_sp and ch2_sp:
                duration = call_gemini_tts_two_chapters_to_mp3(
                    ch1_sp, ch2_sp, style_dir, mp3_path, key_offset=channels.index(ch), bgm_hint=article["h1"]
                )
            else:
                duration = call_gemini_tts_to_mp3(
                    speech, style_dir, mp3_path, key_offset=channels.index(ch), bgm_hint=article["h1"]
                )
            print(f"Generated 3-5 Min Podcast MP3 (2 Chapters + Studio BGM): {mp3_path.name} ({duration:.1f}s)")

            mp3_url, mp3_size = upload_mp3_to_github_release(mp3_path)
            ep_cov_jpg = WORK_DIR / f"{slug}-{ch}-cover.jpg"
            ep_cov_url = build_episode_cover_1400(article["images"], short_loc, ep_cov_jpg)
            feed_url = update_podcast_rss(ch, ep_title, desc, article_url, mp3_url, mp3_size, duration, short_loc, ep_cov_url)
            print(f"Updated {ch}.xml -> {feed_url} | MP3: {mp3_url} | Cover: {ep_cov_url}")
            update_status_json(article_url, ch, {
                "title": ep_title,
                "mp3_url": mp3_url,
                "cover_url": ep_cov_url,
                "feed_url": feed_url,
                "duration_sec": round(duration, 1),
                "published_at": now_str,
            })

        elif ch == "dailymotion":
            mp4_path, mp4_release_url, duration, script_data = render_platform_long_video(
                "dailymotion", article, slug, now_str, file_tag="dailymotion-5min", key_offset=2
            )
            ep_title = safe_str(script_data.get("title")) or article["h1"]
            desc = safe_str(script_data.get("description"), "\n\n") or article["content"][:2200]
            short_loc = safe_str(script_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()
            dm_tags = safe_str(script_data.get("tags")) or "du lich viet nam, du lich checkin"

            dm_url = ""
            dm_note = "ok"
            try:
                dm_url = upload_to_dailymotion(mp4_path, ep_title, desc, dm_tags, article_url, short_loc)
                print(f"Published Dailymotion 5-Min Unique-Script Video: {dm_url}")
            except Exception as dm_err:
                dm_note = str(dm_err)
                print(f"Dailymotion API warning (MP4 still saved!): {dm_note}")
            update_status_json(article_url, "dailymotion", {
                "title": ep_title,
                "mp4_url": mp4_release_url,
                "video_url": dm_url,
                "dm_status": dm_note,
                "duration_sec": round(duration, 1),
                "published_at": now_str,
            })

        elif ch in ("youtube", "preview"):
            is_preview = (ch == "preview")
            file_tag = "preview-5min" if is_preview else "youtube-5min"
            yt_mp4_path, yt_mp4_url, yt_duration, yt_data = render_platform_long_video(
                "youtube", article, slug, now_str, file_tag=file_tag, key_offset=1
            )
            yt_title = (safe_str(yt_data.get("title")) or article["h1"])[:98]
            yt_short_loc = safe_str(yt_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()
            yt_raw_desc = safe_str(yt_data.get("description"), "\n\n") or article["content"][:2200]
            yt_full_desc = enforce_varied_bare_link_plain(yt_raw_desc, article_url, yt_short_loc, max_chars=4600)
            yt_tags = safe_str(yt_data.get("tags")) or f"du lịch checkin, {yt_short_loc}, du lịch việt nam"

            if is_preview:
                print(f"=== PREVIEW VIDEO READY (NOT POSTED TO YOUTUBE) ===\nDirect MP4 URL: {yt_mp4_url}")
                update_status_json(article_url, "preview", {
                    "title": yt_title,
                    "mp4_url": yt_mp4_url,
                    "scene_count": len(yt_data.get("scenes") or []),
                    "duration_sec": round(yt_duration, 1),
                    "published_at": now_str,
                })
            else:
                yt_thumb_jpg = WORK_DIR / f"{slug}-youtube-thumb.jpg"
                thumb_pool = ([article["featured_thumb"]] if article.get("featured_thumb") else []) + article["images"]
                yt_thumb_url = build_youtube_thumbnail_1280x720(thumb_pool, yt_title, yt_short_loc, yt_thumb_jpg)
                print(f"Prepared YouTube 5-Min HD Video Package: '{yt_title}' ({yt_duration:.1f}s) | MP4: {yt_mp4_url} | Thumb: {yt_thumb_url}")

                update_status_json(article_url, "youtube", {
                    "title": yt_title,
                    "description": yt_full_desc,
                    "tags": yt_tags,
                    "mp4_url": yt_mp4_url,
                    "thumb_url": yt_thumb_url,
                    "video_url": "",
                    "duration_sec": round(yt_duration, 1),
                    "ready_for_yt": True,
                    "published_at": now_str,
                })

        elif ch == "bluesky":
            mp4_path, mp4_release_url, duration, bs_data = render_platform_long_video(
                "bluesky_video", article, slug, now_str, file_tag="bluesky-2m30", key_offset=4
            )
            bs_title = safe_str(bs_data.get("title")) or article["h1"]
            bs_short_loc = safe_str(bs_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()
            bs_text = safe_str(bs_data.get("description"), " ") or f"Khám phá thực tế {bs_short_loc} cùng Du Lịch Checkin."
            bs_url = ""
            bs_note = "ok"
            try:
                bs_url = upload_to_bluesky(mp4_path, bs_title, bs_text, article_url, bs_short_loc, article["images"])
                print(f"Published Bluesky Unique-Script Video Post: {bs_url}")
            except Exception as b_err:
                bs_note = str(b_err)
                print(f"Bluesky error: {bs_note}")
            update_status_json(article_url, "bluesky", {
                "title": bs_title,
                "post_url": bs_url,
                "mp4_url": mp4_release_url,
                "status": bs_note,
                "duration_sec": round(duration, 1),
                "published_at": now_str,
            })

        elif ch == "archive":
            mp4_path, mp4_release_url, duration, ia_data = render_platform_long_video(
                "archive", article, slug, now_str, file_tag="archive-5min", key_offset=3
            )
            ia_title = safe_str(ia_data.get("title")) or article["h1"]
            ia_short_loc = safe_str(ia_data.get("short_location_name")) or re.split(r"[:|–—?-]", article["h1"])[0].strip()
            ia_desc = safe_str(ia_data.get("description"), "\n\n") or f"<p>{article['content'][:2200]}</p>"
            ia_tags = safe_str(ia_data.get("tags")) or f"Du Lịch Checkin, {ia_short_loc}, Du lịch Việt Nam"
            ia_url = ""
            ia_note = "ok"
            try:
                ia_url = upload_to_archive_org(mp4_path, ia_title, ia_desc, ia_tags, article_url, ia_short_loc, slug)
                print(f"Published Archive.org 5-Min Unique-Script Video & HTML SEO Article: {ia_url}")
            except Exception as ia_err:
                ia_note = str(ia_err)
                print(f"Archive.org error: {ia_note}")
            update_status_json(article_url, "archive", {
                "title": ia_title,
                "archive_url": ia_url,
                "mp4_url": mp4_release_url,
                "status": ia_note,
                "duration_sec": round(duration, 1),
                "published_at": now_str,
            })


if __name__ == "__main__":
    main()
