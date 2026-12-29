#!/usr/bin/env python3
"""«Немецкий с юмором»: publish next 3 queued scenes. Run from repo root.

Queue scenes are pre-written and pre-voiced (Katja, base64 in item["a"]) by
Muse once a week; GitHub Actions only moves 3 per day into scenes.json.
Then workflow runs humour-deutsch/build.py and commits. Empty queue fails
loudly instead of publishing nothing silently."""
import json, pathlib, sys
QUEUE = pathlib.Path("robots/state/humour_queue.json")
SCENES = pathlib.Path("humour-deutsch/scenes.json")
def main():
    queue = json.loads(QUEUE.read_text(encoding="utf-8")) if QUEUE.exists() else []
    if len(queue) < 3:
        raise SystemExit(f"humour queue has {len(queue)} scenes (<3): Muse must refill it; nothing published")
    scenes = json.loads(SCENES.read_text(encoding="utf-8"))
    titles = {s["t"] for s in scenes}
    new = queue[:3]
    for s in new:
        if s["t"] in titles:
            raise SystemExit(f"duplicate scene in queue: {s['t']}; nothing published")
        for it in s["items"]:
            if not it.get("a"):
                raise SystemExit(f"missing audio in queue scene: {s['t']}")
    scenes.extend(new)
    SCENES.write_text(json.dumps(scenes, ensure_ascii=False), encoding="utf-8")
    QUEUE.write_text(json.dumps(queue[3:], ensure_ascii=False), encoding="utf-8")
    print(f"added 3 scenes, total {len(scenes)}, queue left {len(queue)-3}")
if __name__ == "__main__":
    main()
