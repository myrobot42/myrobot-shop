#!/usr/bin/env python3
"""myrobot.shop daily crawl: find new/changed manufacturer product pages, extract specs with Claude, write a CAPTURE file.
Never writes to data/robots.json. Output: crawler/out/CAPTURE-crawl-<date>.json (paste into admin Bulk Import)."""
import json, os, re, sys, hashlib, datetime, urllib.request, urllib.parse
ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ROOT)
STATE = os.path.join(ROOT, "state.json")
OUT = os.path.join(ROOT, "out")
MODEL = os.environ.get("CRAWL_MODEL", "claude-sonnet-5-5")
MAX_PAGES = int(os.environ.get("MAX_PAGES_PER_BRAND", "40"))
UA = "Mozilla/5.0 (compatible; myrobot-crawler/1.0; +https://myrobot.shop)"

def get_http(url):
    import time, urllib.error
    last = None
    for i in range(4):  # retry: some PCs have flaky DNS (getaddrinfo failed)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            raise  # 404 etc: retrying will not help
        except Exception as e:
            last = e; time.sleep(3 * (i + 1))
    raise last

def get_browser(url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(user_agent=UA)
        pg.goto(url, wait_until="networkidle", timeout=60000); html = pg.content(); b.close()
    return html

def fetch(url, mode):
    try:
        return get_browser(url) if mode == "browser" else get_http(url)
    except Exception as e:
        print(f"  fetch failed {url}: {e}", file=sys.stderr)
        if mode != "browser" and "404" not in str(e):
            try: return get_browser(url)
            except Exception as e2: print(f"  browser fallback failed: {e2}", file=sys.stderr)
        return None

def to_text(html):
    html = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", "\n", html)
    html = re.sub(r"&nbsp;", " ", html)
    return re.sub(r"\n\s*\n+", "\n", html).strip()

def links(html, base, include):
    out = set()
    for h in re.findall(r'href=["\']([^"\'#?]+)', html):
        u = urllib.parse.urljoin(base, h)
        if re.search(include, u): out.add(u.rstrip("/"))
    return sorted(out)

PROMPT = """You extract robot specifications from ONE manufacturer page for the myrobot.shop database.
Rules: use ONLY facts on the page; never invent or estimate; if the page lists several models/variants, return one record per model/variant;
if the page is not a robot product (accessory, news, category page) return []. Return ONLY a JSON array of records.
Each record: id (lowercase-hyphen brand-model), name, brand, cat (one of: Consumer, Humanoid, Industrial, Drones, Educational, Aerospace, Quadruped, Military, Service, Delivery, Medical, Agricultural, AGV/AMR, Disaster Response, Autonomous Vehicles, Aquatic, Social, Research, Telepresence, Exoskeletons, Entertainment, Mecha),
sub, year, origin, status (Active/Pre-order/Announced/Development), price (number in USD only if stated, else "POA"), desc (2 sentences, facts only), tags[], fig "🤖", img "",
height_mm, width_mm, weight_kg, dof, payload_kg, speed_ms, battery_life_typical (minutes), manufacturer_url (the page URL) -- only where stated,
raw_specs: object of EVERY spec on the page as "Label": "value with units", plus "SPECS NOT PUBLISHED BY MANUFACTURER": "<what the page lacks>" and "Source": "<url>".
Do not output score, perf or gallery. Page URL: {url}

PAGE TEXT:
{text}"""

def extract(url, text):
    import anthropic
    c = anthropic.Anthropic()
    m = c.messages.create(model=MODEL, max_tokens=8000, messages=[{"role": "user", "content": PROMPT.format(url=url, text=text[:60000])}])
    s = "".join(b.text for b in m.content if getattr(b, "type", "") == "text").strip()
    s = s[s.find("["): s.rfind("]") + 1]
    return json.loads(s)

def main():
    state = json.load(open(STATE,encoding="utf-8")) if os.path.exists(STATE) else {}
    robots = json.load(open(os.path.join(REPO, "data", "robots.json"),encoding="utf-8"))
    ids = {r["id"] for r in robots}; names = {(r.get("name") or "").lower() for r in robots}
    brands = json.load(open(os.path.join(ROOT, "brands.json"),encoding="utf-8"))
    dpath = os.path.join(ROOT, "discovered.json")
    if os.path.exists(dpath):  # pages found by discover.py today
        urls = [d["url"] for d in json.load(open(dpath, encoding="utf-8")) if d.get("url")]
        if urls: brands.append({"brand": "Discovered", "fetch": "http", "seeds": urls, "include_regex": "^$"})
    new, problems = [], []
    for b in brands:
        print("==", b["brand"])
        found = set()
        for s in b["seeds"]:
            html = fetch(s, b.get("fetch", "http"))
            if not html: problems.append(f"{b['brand']}: seed failed {s}"); continue
            found |= set(links(html, s, b.get("include_regex") or b["link_regex"])); found.add(s.rstrip("/"))
        for n, url in enumerate(sorted(found)[:MAX_PAGES], 1):
            print(f"  [{n}/{min(len(found), MAX_PAGES)}] {url}", flush=True)
            html = fetch(url, b.get("fetch", "http"))
            if not html: problems.append(f"{b['brand']}: page failed {url}"); continue
            text = to_text(html); h = hashlib.sha256(text.encode()).hexdigest()
            if state.get(url, {}).get("hash") == h:
                print("     unchanged, skipped", flush=True); continue
            print("     reading with Claude...", flush=True)
            try: recs = extract(url, text)
            except Exception as e: problems.append(f"extract failed {url}: {e}"); continue
            print(f"     found {len(recs)} robot(s): " + ", ".join(str(r.get('name')) for r in recs), flush=True)
            for r in recs:
                for k in ("score", "perf", "gallery"): r.pop(k, None)
                for k in [k for k, v in r.items() if v in ("", None, [], {})]: r.pop(k)
                r["img"] = ""
                if r.get("id") in ids or (r.get("name") or "").lower() in names:
                    r["_status"] = "already-in-db-review-for-update"
                else: r["_status"] = "NEW"
                new.append(r)
            state[url] = {"hash": h, "seen": datetime.date.today().isoformat()}
    os.makedirs(OUT, exist_ok=True)
    day = datetime.date.today().isoformat()
    only_new = [{k: v for k, v in r.items() if k != "_status"} for r in new if r["_status"] == "NEW"]
    json.dump(only_new, open(os.path.join(OUT, f"CAPTURE-crawl-{day}.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump({"date": day, "new_count": len(only_new), "changed_or_existing": [r["id"] for r in new if r["_status"] != "NEW"], "problems": problems}, open(os.path.join(OUT, f"report-{day}.json"), "w", encoding="utf-8"), indent=1)
    json.dump(state, open(STATE, "w", encoding="utf-8"), indent=1)
    print(f"new records: {len(only_new)}; problems: {len(problems)}")
    if problems and not only_new and len(problems) >= len(brands): sys.exit(1)

if __name__ == "__main__": main()
