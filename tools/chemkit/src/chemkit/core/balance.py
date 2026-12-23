"""Deterministic formulation wt% <-> elemental composition & EDS/XPS/ICP detection limit comparison."""
from chemkit.core.mass import ATOMIC_DATA, parse_formula

# Typical practical detection limits (wt%) for common characterization methods
DETECTION_LIMITS_WT_PCT = {
    "EDS": {"default": 0.1, "H": None, "Li": None, "B": 1.0, "C": 0.5, "N": 0.5, "O": 0.3},
    "XPS": {"default": 0.1, "H": None},
    "ICP-OES": {"default": 0.0005, "H": None, "C": None, "N": None, "O": None, "F": None},
    "ICP-MS": {"default": 0.00001, "H": None, "C": None, "N": None, "O": None, "F": None},
    "XRF": {"default": 0.01, "H": None, "Li": None, "B": None, "C": None, "N": None, "O": None},
}


def formula_element_wt_fractions(formula: str) -> dict[str, float]:
    counts = parse_formula(formula)
    total = sum(ATOMIC_DATA[el][1] * n for el, n in counts.items())
    if total <= 0:
        raise ValueError(f"分子式 {formula} 分子量为零")
    return {el: (ATOMIC_DATA[el][1] * n) / total for el, n in counts.items()}


def compute_elemental_balance(components: list[dict], *, include_detection_limits: bool = True) -> dict:
    """Convert formulation components [{name, formula, wt_pct}] into total elemental wt%."""
    if not components:
        raise ValueError("配方组分列表不能为空")
    total_wt = sum(float(c.get("wt_pct", 0)) for c in components)
    if total_wt <= 0:
        raise ValueError("配方总质量分数须大于 0")

    elem_totals: dict[str, float] = {}
    contributions: dict[str, list[dict]] = {}
    for comp in components:
        wt = float(comp["wt_pct"])
        formula = comp["formula"]
        name = comp.get("name", formula)
        fracs = formula_element_wt_fractions(formula)
        for el, frac in fracs.items():
            el_wt = wt * frac
            elem_totals[el] = elem_totals.get(el, 0.0) + el_wt
            contributions.setdefault(el, []).append({
                "component": name,
                "wt_pct": round(el_wt, 5),
            })

    sorted_elems = sorted(elem_totals.items(), key=lambda kv: -kv[1])
    elements_out = {}
    for el, val in sorted_elems:
        entry = {
            "wt_pct": round(val, 5),
            "normalized_wt_pct": round(val / total_wt * 100.0, 5),
            "sources": contributions[el],
        }
        if include_detection_limits:
            visibility = {}
            for method, limits in DETECTION_LIMITS_WT_PCT.items():
                lim = limits.get(el, limits["default"])
                if lim is None:
                    visibility[method] = "not_measurable"
                elif val < lim:
                    visibility[method] = f"below_dl (<{lim} wt%)"
                elif val < lim * 3:
                    visibility[method] = f"near_dl (~{lim} wt%)"
                else:
                    visibility[method] = "detectable"
            entry["method_visibility"] = visibility
        elements_out[el] = entry

    return {
        "input_total_wt_pct": round(total_wt, 4),
        "components_count": len(components),
        "elements": elements_out,
    }
