"""Thin CLI shell for ChemKit — all commands output compact, deterministic JSON."""
import argparse
import json
from pathlib import Path

from chemkit.core import balance, doc_fetch, mass, pubchem, spectrum


def main():
    parser = argparse.ArgumentParser(prog="chemkit", description="ChemKit deterministic chemistry & materials CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_mass = sub.add_parser("mass", help="精确质量、同位素与 ESI+/ESI- 加合离子")
    p_mass.add_argument("formula")
    p_mass.add_argument("--no-adducts", action="store_true")

    p_col = sub.add_parser("collide", help="多候选分子式 ESI+/ESI- 加合撞车检测")
    p_col.add_argument("formulas", nargs="+")
    p_col.add_argument("--tol-mda", type=float, default=10.0)

    p_steps = sub.add_parser("steps", help="EO/PO/PDMS/CH2 同系物步长扫描")
    p_steps.add_argument("mz", nargs="+", type=float)
    p_steps.add_argument("--tol-da", type=float, default=0.05)

    p_bal = sub.add_parser("balance", help="配方 wt% 转元素含量及 EDS/XPS/ICP 检出限对照")
    p_bal.add_argument("recipe_json", type=Path, help="含 [{name, formula, wt_pct}] 的 JSON 文件")
    p_bal.add_argument("--no-limits", action="store_true")

    p_spec = sub.add_parser("spectrum", help="谱图基线扣除、寻峰与步长扫描")
    p_spec.add_argument("file", type=Path)
    p_spec.add_argument("--prominence", type=float, default=0.05)
    p_spec.add_argument("--max-peaks", type=int, default=30)

    p_pc = sub.add_parser("pubchem", help="PubChem 免登录物性查询")
    p_pc.add_argument("query")
    p_pc.add_argument("--isomers", action="store_true", help="按分子式列出异构体")

    p_pat = sub.add_parser("patent", help="Google Patents 公开正文与权利要求抓取")
    p_pat.add_argument("patent_id")

    p_epmc = sub.add_parser("europepmc", help="EuropePMC 开放文献检索")
    p_epmc.add_argument("query")
    p_epmc.add_argument("--limit", type=int, default=10)

    p_pdf = sub.add_parser("pdf-tables", help="在线或本地 PDF 表格抽取（需 pdfplumber）")
    p_pdf.add_argument("source")
    p_pdf.add_argument("--max-pages", type=int, default=20)

    args = parser.parse_args()
    try:
        if args.cmd == "mass":
            res = mass.formula_mass(args.formula, include_adducts=not args.no_adducts)
        elif args.cmd == "collide":
            res = mass.check_adduct_collisions(args.formulas, tolerance_mda=args.tol_mda)
        elif args.cmd == "steps":
            res = mass.scan_homologous_steps(args.mz, tolerance_da=args.tol_da)
        elif args.cmd == "balance":
            comps = json.loads(args.recipe_json.read_text(encoding="utf-8"))
            res = balance.compute_elemental_balance(comps, include_detection_limits=not args.no_limits)
        elif args.cmd == "spectrum":
            res = spectrum.analyze_spectrum_file(args.file, rel_prominence=args.prominence, max_peaks=args.max_peaks)
        elif args.cmd == "pubchem":
            res = pubchem.lookup_pubchem_isomers(args.query) if args.isomers else pubchem.lookup_pubchem(args.query)
        elif args.cmd == "patent":
            res = doc_fetch.fetch_google_patent(args.patent_id)
        elif args.cmd == "europepmc":
            res = doc_fetch.search_europepmc(args.query, limit=args.limit)
        elif args.cmd == "pdf-tables":
            res = doc_fetch.extract_pdf_tables(args.source, max_pages=args.max_pages)
        else:
            raise ValueError("未知子命令")
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.exit(1, f"{args.cmd} 失败 · {exc}\n")


if __name__ == "__main__":
    main()
