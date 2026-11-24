"""Cost-flow visual: who pays what for each bill (Sankey diagram, PNG + SVG)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, PathPatch  # noqa: E402
from matplotlib.path import Path as MPath  # noqa: E402

from ..cob import inr  # noqa: E402

C_PRIMARY, C_SECONDARY, C_YOU = "#2563eb", "#0d9488", "#f97316"
INK = "#0f172a"


def _ribbon(ax, x0, x1, y0a, y0b, y1a, y1b, color, alpha=0.55):
    """Filled bezier band from left edge (y0a..y0b) at x0 to right edge (y1a..y1b) at x1."""
    xm = (x0 + x1) / 2
    verts = [(x0, y0a), (xm, y0a), (xm, y1a), (x1, y1a), (x1, y1b), (xm, y1b), (xm, y0b), (x0, y0b), (x0, y0a)]
    codes = [MPath.MOVETO, MPath.CURVE4, MPath.CURVE4, MPath.CURVE4, MPath.LINETO, MPath.CURVE4, MPath.CURVE4,
             MPath.CURVE4, MPath.CLOSEPOLY]
    ax.add_patch(PathPatch(MPath(verts, codes), facecolor=color, edgecolor="none", alpha=alpha, zorder=1))


def draw_cost_flow(facts: dict, out_dir: Path) -> tuple[Path, Path]:
    best = facts["optimization"]["best"]
    ins = {k: p["policy"]["insurer"] for k, p in facts["plans"].items()}
    who = {"SX": "Aarav - ACL surgery", "PT": "Priya - physiotherapy"}
    results = sorted(best.claims, key=lambda r: 0 if r.claim.id == "SX" else 1)

    # right-hand nodes: Insurer(s) then You, in a stable order
    right_keys = sorted(ins, key=lambda k: -sum(1 for r in results if r.primary.plan == k)) + ["YOU"]
    right_label = {**ins, "YOU": "You pay (out-of-pocket)"}

    links = []  # (left_idx, right_key, value, color, role_text)
    for i, r in enumerate(results):
        if r.primary.paid > 0:
            links.append((i, r.primary.plan, r.primary.paid, C_PRIMARY, "primary"))
        if r.secondary.paid > 0:
            links.append((i, r.secondary.plan, r.secondary.paid, C_SECONDARY, "secondary"))
        links.append((i, "YOU", r.patient_oop, C_YOU, "you"))
    total = float(best.total_billed)
    gap = 0.04 * total
    H = total + gap * (len(results) - 1)

    fig, ax = plt.subplots(figsize=(14, 8.2))
    ax.set_xlim(-0.05, 1.12)
    ax.set_ylim(-0.24 * H, H * 1.17)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    xL, xR, bw = 0.17, 0.80, 0.018

    # left nodes (top to bottom)
    left_y, y = {}, H
    for i, r in enumerate(results):
        h = float(r.claim.billed)
        left_y[i] = (y - h, y)
        y -= h + gap
    # right nodes
    right_tot = {k: sum(float(v) for (_, rk, v, _, _) in links if rk == k) for k in right_keys}
    rgap = 0.05 * total
    right_y, y = {}, H
    for k in right_keys:
        h = right_tot[k]
        right_y[k] = (y - h, y)
        y -= h + rgap

    # ribbons
    l_off = {i: left_y[i][1] for i in left_y}
    r_off = {k: right_y[k][1] for k in right_y}
    order = sorted(links, key=lambda l: (l[0], right_keys.index(l[1])))
    for (i, rk, v, color, role) in order:
        v = float(v)
        y0a, y0b = l_off[i], l_off[i] - v
        y1a, y1b = r_off[rk], r_off[rk] - v
        l_off[i], r_off[rk] = y0b, y1b
        _ribbon(ax, xL + bw, xR, y0a, y0b, y1a, y1b, color)

    # node bars + labels
    for i, r in enumerate(results):
        lo, hi = left_y[i]
        ax.add_patch(FancyBboxPatch((xL, lo), bw, hi - lo, boxstyle="square,pad=0", fc=INK, ec="none", zorder=3))
        ax.text(xL - 0.012, (lo + hi) / 2, f"{who[r.claim.id]}\nbilled {inr(r.claim.billed)}", ha="right", va="center",
                fontsize=12.5, color=INK, fontweight="bold")
    for k in right_keys:
        lo, hi = right_y[k]
        col = C_YOU if k == "YOU" else INK
        ax.add_patch(FancyBboxPatch((xR, lo), bw, max(hi - lo, 0.003 * H), boxstyle="square,pad=0", fc=col, ec="none", zorder=3))
        lines = [f"{right_label[k]}  {inr(Decimal(str(round(right_tot[k], 2))))}"]
        for r in results:
            for leg, role in ((r.primary, "primary"), (r.secondary, "secondary")):
                if k != "YOU" and leg.plan == k and leg.paid > 0:
                    lines.append(f"   {who[r.claim.id].split(' - ')[1]} ({role}): {inr(leg.paid)}")
            if k == "YOU":
                lines.append(f"   {who[r.claim.id].split(' - ')[1]}: {inr(r.patient_oop)}")
        mid = (lo + hi) / 2
        ax.text(xR + bw + 0.012, mid, "\n".join(lines), ha="left", va="center", fontsize=11.5, color=col if k == "YOU" else INK,
                fontweight="normal", linespacing=1.5)
        # bold first line overlay
        ax.text(xR + bw + 0.012, mid + 0.0, "", fontsize=1)

    # title + headline
    ax.text(0.5, H * 1.14, "DuCO-Agent: who pays what", ha="center", fontsize=20, fontweight="bold", color=INK)
    ax.text(0.5, H * 1.075,
            f"Total bills {inr(best.total_billed)}   |   Insurers pay {inr(best.total_billed - best.total_oop)}   |   "
            f"You pay about {inr(best.total_oop)}",
            ha="center", fontsize=13.5, color=INK)
    # legend
    lx, ly = 0.05, -0.10 * H
    for j, (c, t) in enumerate([(C_PRIMARY, "Primary insurer pays first"), (C_SECONDARY, "Secondary insurer pays the balance (per its COB clause)"),
                                (C_YOU, "Your out-of-pocket share")]):
        ax.add_patch(FancyBboxPatch((lx, ly - j * 0.045 * H), 0.02, 0.03 * H, boxstyle="square,pad=0", fc=c, ec="none", alpha=0.75))
        ax.text(lx + 0.03, ly - j * 0.045 * H + 0.015 * H, t, va="center", fontsize=11.5, color=INK)
    ax.text(1.10, -0.22 * H, "Estimate based on mock plan data - see report.md for assumptions", ha="right", fontsize=9.5, color="#64748b")

    png, svg = out_dir / "cost_flow.png", out_dir / "cost_flow.svg"
    fig.savefig(png, dpi=150, bbox_inches="tight", facecolor="white")
    fig.savefig(svg, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return png, svg
