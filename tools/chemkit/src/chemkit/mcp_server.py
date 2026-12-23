"""Optional thin MCP server shell wrapping chemkit.core (requires `mcp` extra)."""
from chemkit.core import balance, doc_fetch, mass, pubchem, spectrum


def create_server():
    try:
        from mcp.server.fastmcp import FastMCP  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "未安装 mcp 库，请运行 `pip install -e 'tools/chemkit[mcp]'` 以启用 MCP 壳。"
        ) from exc

    mcp = FastMCP("chemkit")

    @mcp.tool()
    def chemkit_mass(formula: str, include_adducts: bool = True) -> dict:
        """Compute exact monoisotopic mass, average MW, RDB, isotope hints, and ESI+/ESI- adducts."""
        return mass.formula_mass(formula, include_adducts=include_adducts)

    @mcp.tool()
    def chemkit_steps(mz_values: list[float], tolerance_da: float = 0.05) -> dict:
        """Scan m/z spacing against EO, PO, PDMS, CH2, and PFPE homologous repeat units."""
        return mass.scan_homologous_steps(mz_values, tolerance_da=tolerance_da)

    @mcp.tool()
    def chemkit_balance(components: list[dict], include_detection_limits: bool = True) -> dict:
        """Convert recipe wt% components into elemental wt% and compare with EDS/XPS/ICP detection limits."""
        return balance.compute_elemental_balance(components, include_detection_limits=include_detection_limits)

    @mcp.tool()
    def chemkit_spectrum(file_path: str, rel_prominence: float = 0.05, max_peaks: int = 30) -> dict:
        """Baseline-subtract and pick peaks from .csv/.xy/.jdx spectrum export."""
        return spectrum.analyze_spectrum_file(file_path, rel_prominence=rel_prominence, max_peaks=max_peaks)

    @mcp.tool()
    def chemkit_pubchem(query: str) -> dict:
        """Query PubChem PUG REST for compound properties by name, CAS, or CID."""
        return pubchem.lookup_pubchem(query)

    @mcp.tool()
    def chemkit_patent(patent_id_or_url: str) -> dict:
        """Fetch public patent title, abstract, claims, and description excerpt from Google Patents."""
        return doc_fetch.fetch_google_patent(patent_id_or_url)

    return mcp


def main():
    create_server().run()


if __name__ == "__main__":
    main()
