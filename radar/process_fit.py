"""
Does this company make something we machine? (M22)

The problem
-----------
`company_fit` scores what a business IS, not what it MAKES. A cabinet shop, a
pulp mill and a pressboard plant are all `manufacturer`, all multiplier 1.0.

So a $478.8M plant turning wood fibre into electrical-grade insulation board for
high-voltage transformers scored WATCH 22.4 and sat near the top of a Canadian
report. It is a wood company. It is a large investment. It is in the
highest-weighted region. Every dimension the model measures says "good lead",
and not one of them asks whether a beam saw, a CNC router, an edgebander or a
sander appears anywhere in that factory. None of them do.

The approach
------------
Penalise, never promote. A term from OUT_OF_SCOPE demotes the signal; nothing
else changes it. That asymmetry is deliberate: a wrong demotion loses a real
lead, so demotion has to be earned by an explicit match, while an unrecognised
company keeps its full score and reaches a human.

CORE exists only to protect against a company that is clearly in scope being
caught by a stray out-of-scope word - a cabinet maker installing a biomass
boiler, say. Core wins ties.

This is a keyword model and it is wrong sometimes. It records WHY it demoted
something, on the signal, so a wrong call is visible in the report rather than
buried in a number.
"""
import re


# What we machine. Panels, solid wood, and the shops that cut, bore, edge,
# sand, press and assemble them.
CORE = (
    "cabinet", "cabinetry", "casegood", "case good", "millwork", "joinery",
    "furniture", "upholster", "closet", "store fixture", "shopfitting",
    "countertop", "worktop", "benchtop", "door", "window", "stair",
    "flooring", "moulding", "molding", "panel", "veneer", "plywood",
    "melamine", "mdf", "particleboard", "edgeband", "high-pressure laminate",
    "mass timber", "glulam", "glue-laminated", "glue laminated", "clt",
    "cross-laminated", "cross laminated", "truss", "modular hous",
    "prefabricated", "prefab", "component", "cnc", "nesting", "machining centre",
    "machining center",
)

# Wood, but not our machines. These are chemical, fibre and pulp processes:
# digesters, presses, kilns, treatment cylinders, pellet dies, paper machines.
# A beam saw never appears in any of them.
OUT_OF_SCOPE = (
    "pulp", "paper mill", "papermaking", "tissue", "newsprint", "linerboard",
    "containerboard", "corrugat", "cellulose", "dissolving pulp", "viscose",
    "pressboard", "insulation board", "transformer", "electrical-grade",
    "pellet", "biomass", "biofuel", "bioenergy", "black liquor",
    "wood preserv", "pressure treat", "lumber treatment", "creosote",
    "charcoal", "mulch", "landscape product", "animal bedding",
    "chip export", "wood chip export", "log export", "raw log",
    "nanocellulose", "lignin", "wood plastic composite", "resin plant",
    "adhesive plant", "formaldehyde",
    # Primary breakdown: headrigs, edgers, trimmers, kilns. A sawmill is a wood
    # business whose machine list has nothing in common with ours - the same
    # error as the pressboard plant, caught a week later in a different costume
    # when a 135-acre hardwood sawmill and kiln purchase ranked second in a US
    # report. This matters more in Canada, where sawmills, pulp and forestry
    # dominate the trade press.
    "sawmill", "saw mill", "kiln", "kiln-dry", "kiln dry", "headrig",
    "debark", "log yard", "planer mill", "stud mill", "chip mill",
    "lumber mill", "lumber milling", "primary breakdown", "green mill",
    # Secondary manufacturing, WRONG MACHINE FAMILY. This third category is the
    # one the first two versions of this filter had no slot for, and it is the
    # subtlest of the three.
    #
    # A finger-joint stud line is genuinely value-added secondary manufacturing:
    # short sawmill offcuts in, full-length studs out. Every instinct says
    # prospect. But the machines are continuous linear profiling and pressing
    # lines - a different set of OEMs - and there is no CNC router, no
    # panel sizing, no edgebander and no 5-axis joinery anywhere in it.
    #
    # Missed on 2026-11-05: a finger-joint plant's $475,000 to "replace aging
    # machinery" ranked FIRST in the Canadian report and was written up as the
    # call of the week. The wording was perfect and the machine family was
    # somebody else's.
    "finger joint", "finger-joint", "fingerjoint", "finger jointing",
    "stud line", "vertical stud", "dimension lumber", "spf lumber",
    "structural lumber", "linear profiling", "whole log chip",
    "whole-log chip", "chipper", "drum debarker", "ring debarker",
)

OUT_OF_SCOPE_MULTIPLIER = 0.2


def _hit(term, text):
    """
    Match a term at a word boundary on the LEFT only.

    Left-anchored so "cabinet" still matches "cabinets" and "cabinetry", which
    is what we want. Anchored at all so "door" stops matching "outdoor" - a
    detail that only shows up once a term list is long enough to collide with
    ordinary English.
    """
    return re.search(r"\b" + re.escape(term), text) is not None


def classify(signal, cfg=None):
    """
    Returns (multiplier, reason). Reason is '' when nothing was applied.

    Reads the company name and the summary together: the summary is where a
    source actually says what the plant makes.
    """
    cfg = cfg or {}
    pcfg = cfg.get("process_fit") or {}
    if pcfg.get("enabled") is False:
        return 1.0, ""

    core = tuple(pcfg.get("core") or CORE)
    out = tuple(pcfg.get("out_of_scope") or OUT_OF_SCOPE)
    mult = float(pcfg.get("multiplier", OUT_OF_SCOPE_MULTIPLIER))

    company = str(signal.get("company") or "")
    summary = str(signal.get("summary") or "")
    text = f"{company} {summary} {signal.get('signal_type') or ''}".lower()

    # The out-of-scope scan reads everything. The core scan reads only the
    # company name and the FIRST sentence - the factual claim about what the
    # business makes.
    #
    # Scoped after a transformer-insulation plant survived the filter because a
    # later sentence said it was "closer to paper and board manufacturing than
    # to panel processing". The word "panel" in a sentence explaining why
    # something is NOT a panel shop rescued it. Analyst commentary, a quoted
    # objection, a comparison to a competitor - any of them can drop an
    # in-scope word into an out-of-scope summary.
    first = re.split(r"(?<=[.!?])\s", summary.strip(), maxsplit=1)[0] if summary else ""
    core_text = f"{company} {first}".lower()

    hits_core = [k for k in core if _hit(k, core_text)]
    hits_out = [k for k in out if _hit(k, text)]

    if not hits_out:
        return 1.0, ""

    # A cabinet maker that installs a biomass boiler is still a cabinet maker.
    # Core beats out-of-scope, because the thing they SELL decides the fit.
    if hits_core:
        return 1.0, ""

    shown = ", ".join(sorted(hits_out)[:3])
    return mult, (f"process fit: nothing we machine - the source describes "
                  f"{shown}, which is fibre, chemical or energy processing "
                  f"rather than panel or solid-wood work")


def annotate(signals, cfg=None):
    """Attach process_fit and process_fit_why to each signal, in place."""
    for s in signals:
        m, why = classify(s, cfg)
        s["process_fit"] = m
        s["process_fit_why"] = why
    return signals
