#!/usr/bin/env python3
"""Writes the numbers in results/ into the tables of README.md and docs/benchmarks.md, and the charts.

Each gateway ran three times. The tables have the middle one, except for losses and the
most memory used, which are the worst.
"""
import json, re
from pathlib import Path
from statistics import median

HERE = Path(__file__).parent
NAMES = {"aorta": "aorta", "telegraf": "Telegraf", "node-red": "Node-RED", "ekuiper": "eKuiper", "thingsboard": "ThingsBoard Gateway"}
outages = [json.loads(l) for l in (HERE / "results/outages.jsonl").read_text().splitlines()]


def rows(g):
    """The runs of one gateway, by rate."""
    by = {}
    for l in (HERE / f"results/{g}.jsonl").read_text().splitlines():
        d = json.loads(l)
        by.setdefault(d["target_rate"], []).append(d)
    return by


def keeps_up(runs, rate):
    """At least 90% of the offered rate comes out during the run, and less than 1% is lost, in most runs."""
    good = [d["offered_per_s"] >= 0.9 * rate and d["delivered_per_s"] >= 0.9 * d["offered_per_s"] and d["loss_pct"] < 1 for d in runs]
    return sum(good) * 2 > len(good)


facts = {}
for g in NAMES:
    by = rows(g)
    best = max(r for r in by if keeps_up(by[r], r))
    of = lambda mode, key: [o[key] for o in outages if o["gateway"] == g and o["mode"] == mode]
    facts[g] = {
        "runs": (len(of("outage", "lost")), len(of("kill", "lost"))), "outage": max(of("outage", "lost_pct")), "kill": max(of("kill", "lost_pct")),
        "ram": median(of("outage", "rss_mb")), "peak": max(of("outage", "peak_rss_mb") + of("kill", "peak_rss_mb")),
        "rate": best, "calm": median(d["cpu_s"] / 4 for d in by[1000]), "cpu": median(d["cpu_s"] / 4 for d in by[10000]) if 10000 in by else None,
        "p99": median(d["p99_ms"] for d in by[10000]) if 10000 in by else None,
    }

loss = lambda x: "0" if x == 0 else f"{x:.0f}%" if x >= 1 else f"{x:.2g}%"
mb = lambda x: f"{x:.0f} MB"


def table(head, cells):
    """A Markdown table with one row for each gateway, and aorta in bold."""
    out = ["| | " + " | ".join(head) + " |", "|---|" + "---:|" * len(head)]
    for g, name in NAMES.items():
        row = [name] + cells(facts[g], g)
        out.append("| " + " | ".join(f"**{c}**" if g == "aorta" else c for c in row) + " |")
    return "\n".join(out)


rate = lambda f, g: f"{f['rate']:,}" + ("+" if g == "aorta" else "")
core = lambda x: f"{100 * x:.0f}% of a core" if x is not None else "too slow"
p99 = lambda f: f"{f['p99']:.1f} ms" if f["p99"] is not None else "too slow"
tables = {
    "main": table(["Lost: outage", "Lost: outage + crash", "Memory", "CPU"],
                  lambda f, g: [loss(f["outage"]), loss(f["kill"]), mb(f["peak"]), core(f["calm"])]),
    "loss": table(["Cloud away", "Cloud away, and a crash"], lambda f, g: [loss(f["outage"]), loss(f["kill"])]),
    "ram": table(["While all is well", "Most, during the outage"], lambda f, g: [mb(f["ram"]), mb(f["peak"])]),
    "speed": table(["CPU at 1,000/s", "CPU at 10,000/s", "p99 latency at 10,000/s", "Keeps up with"], lambda f, g: [core(f["calm"]), core(f["cpu"]), p99(f), rate(f, g) + "/s"]),
}
for page in ("README.md", "docs/benchmarks.md"):
    path = HERE.parent / page
    path.write_text(re.sub(r"(<!-- bench:(\w+) -->\n).*?(<!-- /bench -->)", lambda m: m[1] + "\n" + tables[m[2]] + "\n\n" + m[3], path.read_text(), flags=re.S))
print(json.dumps(facts, indent=1))


def chart(ink, soft, rail, mine, other):
    """Two sets of bars: what a crash in an outage costs, and the memory. aorta has the only color."""
    W, LEFT, GAP, ROW, TOP = 880, 158, 56, 34, 62
    half = (W - LEFT - GAP) / 2
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {TOP + ROW * len(NAMES) + 8}" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif" font-size="15">']
    out.append("<title>Readings lost and memory used, aorta against four other gateways</title>")
    panels = [(LEFT, "Readings lost", "cloud away 30 s, crash in the middle", "kill", 100, lambda v: "0" if v == 0 else f"{v:.0f}%" if v >= 1 else f"{v:.2g}%"),
              (LEFT + half + GAP, "Memory", "at 1,000 readings a second", "peak", max(f["peak"] for f in facts.values()), lambda v: f"{v:.0f} MB")]
    for x, title, note, _, _, _ in panels:
        out.append(f'<text x="{x:.0f}" y="18" font-weight="600" font-size="17" fill="{ink}">{title}</text><text x="{x:.0f}" y="39" font-size="13" fill="{soft}">{note}</text>')
    for i, (g, name) in enumerate(NAMES.items()):
        y = TOP + i * ROW
        me = g == "aorta"
        out.append(f'<text x="{LEFT - 14}" y="{y + 15}" text-anchor="end" fill="{ink if me else soft}"{" font-weight=" + chr(34) + "700" + chr(34) if me else ""}>{name.removesuffix(" Gateway")}</text>')
        for x, _, _, key, top, show in panels:
            v = facts[g][key]
            room = half - 62
            w = max(v / top * room, 2) if v else 0
            r = min(4, w / 2)
            if v:
                out.append(f'<path d="M{x:.0f} {y}h{w - r:.1f}q{r} 0 {r} {r}v{20 - 2 * r}q0 {r} -{r} {r}h-{w - r:.1f}z" fill="{mine if me else other}"/>')
            out.append(f'<text x="{x + w + 8:.1f}" y="{y + 15}" fill="{ink if me else soft}"{" font-weight=" + chr(34) + "700" + chr(34) if me else ""}>{show(v)}</text>')
    out.append(f'<path d="M{LEFT} {TOP - 6}v{ROW * len(NAMES) - 2}M{LEFT + half + GAP:.0f} {TOP - 6}v{ROW * len(NAMES) - 2}" stroke="{rail}" fill="none"/></svg>\n')
    return "".join(out)


brand = HERE.parent / "docs/brand"
(brand / "compare-light.svg").write_text(chart("#1f2328", "#59636e", "#d1d9e0", "#dc1f3a", "#afb8c1"))
(brand / "compare-dark.svg").write_text(chart("#f0f6fc", "#9198a1", "#3d444d", "#f0344f", "#57606a"))
