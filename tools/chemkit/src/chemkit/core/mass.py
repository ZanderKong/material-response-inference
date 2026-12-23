"""Deterministic exact monoisotopic mass, average MW, ESI+/ESI- adducts, collision checks, and oligomer step scanner."""
import re

# IUPAC monoisotopic mass (most abundant isotope) and standard atomic weight
ATOMIC_DATA = {
    "H": (1.0078250322, 1.00794),
    "B": (11.00930536, 10.811),
    "C": (12.00000000, 12.0107),
    "N": (14.0030740044, 14.0067),
    "O": (15.9949146196, 15.9994),
    "F": (18.9984031627, 18.9984032),
    "Na": (22.9897692820, 22.98976928),
    "Mg": (23.985041697, 24.3050),
    "Al": (26.98153853, 26.9815386),
    "Si": (27.9769265347, 28.0855),
    "P": (30.9737619984, 30.973762),
    "S": (31.9720711744, 32.065),
    "Cl": (34.968852682, 35.453),
    "K": (38.9637064864, 39.0983),
    "Ca": (39.962590863, 40.078),
    "Ti": (47.94794198, 47.867),
    "Cr": (51.94050623, 51.9961),
    "Mn": (54.93804391, 54.938045),
    "Fe": (55.93493633, 55.845),
    "Co": (58.93319429, 58.933195),
    "Ni": (57.93534241, 58.6934),
    "Cu": (62.92959772, 63.546),
    "Zn": (63.92914201, 65.38),
    "Br": (78.9183376, 79.904),
    "Ag": (106.9050916, 107.8682),
    "Sn": (119.90220163, 118.710),
    "I": (126.9044719, 126.90447),
    "Ba": (137.90524700, 137.327),
    "Pt": (194.9647917, 195.084),
    "Au": (196.96656879, 196.966569),
    "Pb": (207.9766525, 207.2),
}

ELECTRON_MASS = 0.0005485799

ESI_POS_ADDUCTS = {
    "[M+H]+": (1, 1.0078250322 - ELECTRON_MASS),
    "[M+NH4]+": (1, 18.0343741332 - ELECTRON_MASS),
    "[M+Na]+": (1, 22.9897692820 - ELECTRON_MASS),
    "[M+K]+": (1, 38.9637064864 - ELECTRON_MASS),
    "[M+CH3OH+H]+": (1, 33.03403978 - ELECTRON_MASS),
    "[M+ACN+H]+": (1, 42.03437413 - ELECTRON_MASS),
    "[M+2H]2+": (2, 2 * (1.0078250322 - ELECTRON_MASS)),
    "[2M+H]+": (1, 1.0078250322 - ELECTRON_MASS),
    "[2M+Na]+": (1, 22.9897692820 - ELECTRON_MASS),
}

ESI_NEG_ADDUCTS = {
    "[M-H]-": (1, -(1.0078250322 - ELECTRON_MASS)),
    "[M+Cl]-": (1, 34.968852682 + ELECTRON_MASS),
    "[M+HCOO]-": (1, 44.99820127 + ELECTRON_MASS),
    "[M+CH3COO]-": (1, 59.01385133 + ELECTRON_MASS),
    "[M-H2O-H]-": (1, -(19.01838971 - ELECTRON_MASS)),
    "[2M-H]-": (1, -(1.0078250322 - ELECTRON_MASS)),
}

HOMOLOGOUS_UNITS = {
    "CH2": 14.01565006,
    "C2H4O (EO / PEG)": 44.02621475,
    "C3H6O (PO / PPG)": 58.04186481,
    "C4H8O (BO / PTMG)": 72.05751487,
    "C2H6SiO (PDMS)": 74.01879128,
    "CF2 (PTFE / PFPE)": 49.99680633,
    "C3F6O (PFPE-K)": 165.9853336,
}

_TOKEN_RE = re.compile(r"([A-Z][a-z]?)(\d*)|(\()|(\))(\d*)")


def parse_formula(formula: str) -> dict[str, int]:
    """Parse chemical formula including parentheses, e.g. C12H11NO or Ca(OH)2."""
    text = (formula or "").strip()
    if not text:
        raise ValueError("分子式不能为空")
    stack: list[dict[str, int]] = [{}]
    pos = 0
    for match in _TOKEN_RE.finditer(text):
        if match.start() != pos:
            raise ValueError(f"无法解析分子式片段: {text[pos:match.start()]}")
        pos = match.end()
        elem, count_s, lparen, rparen, rcount_s = match.groups()
        if elem:
            if elem not in ATOMIC_DATA:
                raise ValueError(f"未知元素符号: {elem}")
            cnt = int(count_s) if count_s else 1
            stack[-1][elem] = stack[-1].get(elem, 0) + cnt
        elif lparen:
            stack.append({})
        elif rparen:
            if len(stack) < 2:
                raise ValueError("分子式括号不匹配")
            group = stack.pop()
            mult = int(rcount_s) if rcount_s else 1
            for k, v in group.items():
                stack[-1][k] = stack[-1].get(k, 0) + v * mult
    if pos != len(text) or len(stack) != 1:
        raise ValueError(f"无法完整解析分子式: {text}")
    return stack[0]


def formula_mass(formula: str, *, include_adducts: bool = True) -> dict:
    counts = parse_formula(formula)
    mono = sum(ATOMIC_DATA[el][0] * n for el, n in counts.items())
    avg = sum(ATOMIC_DATA[el][1] * n for el, n in counts.items())
    # Nitrogen rule & RDB (rings + double bonds) for organic formulas
    c = counts.get("C", 0) + counts.get("Si", 0)
    h = counts.get("H", 0) + counts.get("F", 0) + counts.get("Cl", 0) + counts.get("Br", 0) + counts.get("I", 0)
    n_cnt = counts.get("N", 0) + counts.get("P", 0)
    rdb = c - h / 2.0 + n_cnt / 2.0 + 1.0 if c > 0 else None

    result = {
        "formula": formula.strip(),
        "elements": counts,
        "monoisotopic_mass": round(mono, 6),
        "average_mw": round(avg, 4),
        "rdb": round(rdb, 2) if rdb is not None else None,
        "isotope_hints": {
            "M+1_C13_pct": round(counts.get("C", 0) * 1.07 + counts.get("N", 0) * 0.37, 2),
            "M+2_Cl_Br_S_pct": round(
                counts.get("Cl", 0) * 32.0 + counts.get("Br", 0) * 97.3 + counts.get("S", 0) * 4.25 + counts.get("Si", 0) * 3.35,
                2,
            ),
        },
    }
    if include_adducts:
        pos = {}
        for name, (z, delta) in ESI_POS_ADDUCTS.items():
            mult = 2 if name.startswith("[2M") else 1
            pos[name] = round((mult * mono + delta) / z, 5)
        neg = {}
        for name, (z, delta) in ESI_NEG_ADDUCTS.items():
            mult = 2 if name.startswith("[2M") else 1
            neg[name] = round((mult * mono + delta) / z, 5)
        result["esi_pos"] = pos
        result["esi_neg"] = neg
    return result


def check_adduct_collisions(formulas: list[str], *, tolerance_mda: float = 10.0) -> dict:
    """Detect ESI+/ESI- adduct m/z collisions across candidate formulas within tolerance_mda."""
    entries = []
    for f in formulas:
        info = formula_mass(f, include_adducts=True)
        for mode, tbl in (("ESI+", info["esi_pos"]), ("ESI-", info["esi_neg"])):
            for adduct, mz in tbl.items():
                entries.append((f, mode, adduct, mz))
    collisions = []
    tol_da = tolerance_mda / 1000.0
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            f1, m1, a1, mz1 = entries[i]
            f2, m2, a2, mz2 = entries[j]
            if f1 == f2 or m1 != m2:
                continue
            diff = abs(mz1 - mz2)
            if diff <= tol_da:
                collisions.append({
                    "mode": m1,
                    "a": f"{f1} {a1}",
                    "mz_a": mz1,
                    "b": f"{f2} {a2}",
                    "mz_b": mz2,
                    "delta_mda": round(diff * 1000.0, 3),
                })
    return {"tolerance_mda": tolerance_mda, "collisions": collisions}


def scan_homologous_steps(mz_values: list[float], *, tolerance_da: float = 0.05) -> dict:
    """Scan adjacent and pairwise m/z differences against EO/PO/PDMS/CH2/PFPE repeat units."""
    vals = sorted(float(v) for v in mz_values)
    diffs = []
    matches = []
    for i in range(len(vals) - 1):
        d = vals[i + 1] - vals[i]
        diffs.append({"from": vals[i], "to": vals[i + 1], "delta": round(d, 5)})
        for unit_name, unit_mass in HOMOLOGOUS_UNITS.items():
            err = abs(d - unit_mass)
            if err <= tolerance_da:
                matches.append({
                    "from": vals[i],
                    "to": vals[i + 1],
                    "delta": round(d, 5),
                    "unit": unit_name,
                    "theoretical": round(unit_mass, 5),
                    "error_mda": round(err * 1000.0, 2),
                })
    return {"sorted_mz": vals, "adjacent_deltas": diffs, "matched_steps": matches}
