#!/usr/bin/env python3
"""Daily robot discovery: asks Claude (with web search) for robots launched/announced in the last N days,
drops any already in data/robots.json, and writes crawler/discovered.json (url list). crawl.py then reads those pages
and extracts full specs. Never writes to data/robots.json."""
import json, os, sys, datetime
ROOT = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(ROOT)
MODEL = os.environ.get("CRAWL_MODEL", "claude-sonnet-5-5")
DAYS = int(os.environ.get("DISCOVER_DAYS", "7"))
TOPICS = [
 "humanoid robots and quadruped robots",
 "consumer robots: robot vacuums, robot mowers, pool robots, window cleaners, companion and toy robots",
 "industrial, collaborative (cobot), warehouse AMR/AGV, agricultural and delivery robots",
 "medical/surgical robots, exoskeletons, drones and underwater robots",
]
PROMPT = """Today is {today}. Use web search to find robots NEWLY launched, announced, opened for pre-order or released in the last {days} days: {topic}.
Rules: only real products with a named maker and model; prefer the manufacturer's own product or press page as the url; skip concept art, rumours,
software-only news and anything older than {days} days; do not invent. Return ONLY a JSON array (max 15) of
{{"brand":"","name":"","url":"<manufacturer or best source page>","date":"YYYY-MM-DD or empty","why":"one short line"}}. Return [] if you find nothing."""

def ask(client, topic):
    m = client.messages.create(model=MODEL, max_tokens=4000,
        tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 8}],
        messages=[{"role": "user", "content": PROMPT.format(today=datetime.date.today().isoformat(), days=DAYS, topic=topic)}])
    s = "".join(b.text for b in m.content if getattr(b, "type", "") == "text")
    a, b = s.find("["), s.rfind("]")
    return json.loads(s[a:b + 1]) if a >= 0 and b > a else []

def main():
    import anthropic
    client = anthropic.Anthropic()
    robots = json.load(open(os.path.join(REPO, "data", "robots.json"), encoding="utf-8"))
    have = {(r.get("name") or "").lower() for r in robots} | {((r.get("brand") or "") + " " + (r.get("name") or "")).lower() for r in robots}
    seen = set(); out = []; problems = []
    for t in TOPICS:
        print("search:", t, flush=True)
        try: items = ask(client, t)
        except Exception as e: problems.append(f"{t}: {e}"); continue
        for it in items:
            nm = (it.get("name") or "").strip(); br = (it.get("brand") or "").strip(); url = (it.get("url") or "").strip()
            key = (br + " " + nm).lower()
            if not nm or not url.startswith("http") or key in seen or nm.lower() in have or key in have: continue
            seen.add(key); out.append(it); print("   new candidate:", br, nm, flush=True)
    day = datetime.date.today().isoformat()
    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    json.dump(out, open(os.path.join(ROOT, "discovered.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump({"date": day, "candidates": out, "problems": problems}, open(os.path.join(ROOT, "out", f"discovery-{day}.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"candidates: {len(out)}; problems: {len(problems)}")
    if problems and not out and len(problems) >= len(TOPICS): sys.exit(1)

if __name__ == "__main__": main()
