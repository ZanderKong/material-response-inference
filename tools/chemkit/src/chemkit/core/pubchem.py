"""Zero-login public chemical property & isomer lookup via PubChem PUG REST and ChEMBL."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

USER_AGENT = "mri-chemkit/0.1 (+https://github.com/)"
PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
PUBCHEM_PROPS = (
    "MolecularFormula,MolecularWeight,ExactMass,MonoisotopicMass,"
    "CanonicalSMILES,InChIKey,IUPACName,XLogP,TPSA,HBondDonorCount,HBondAcceptorCount"
)


def _get_json(url: str, *, timeout: float = 15.0) -> dict:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} 请求失败: {url}") from exc
    except URLError as exc:
        raise RuntimeError(f"网络连接失败: {exc.reason}") from exc


def lookup_pubchem(query: str, *, timeout: float = 15.0) -> dict:
    """Query PubChem by CID (numeric) or compound name/CAS."""
    q = str(query).strip()
    if not q:
        raise ValueError("查询词不能为空")
    if q.isdigit():
        url = f"{PUBCHEM_BASE}/compound/cid/{q}/property/{PUBCHEM_PROPS}/JSON"
    else:
        url = f"{PUBCHEM_BASE}/compound/name/{quote(q)}/property/{PUBCHEM_PROPS}/JSON"
    data = _get_json(url, timeout=timeout)
    props = data.get("PropertyTable", {}).get("Properties", [])
    return {
        "source": "PubChem PUG REST",
        "query": q,
        "count": len(props),
        "compounds": props[:10],
    }


def lookup_pubchem_isomers(formula: str, *, limit: int = 15, timeout: float = 15.0) -> dict:
    """List top PubChem CIDs matching a molecular formula."""
    f = str(formula).strip()
    if not f:
        raise ValueError("分子式不能为空")
    url = f"{PUBCHEM_BASE}/compound/fastformula/{quote(f)}/cids/JSON?MaxRecords={int(limit)}"
    data = _get_json(url, timeout=timeout)
    cids = data.get("IdentifierList", {}).get("CID", [])[:limit]
    if not cids:
        return {"source": "PubChem PUG REST", "formula": f, "count": 0, "compounds": []}
    cid_str = ",".join(str(c) for c in cids)
    prop_url = f"{PUBCHEM_BASE}/compound/cid/{cid_str}/property/IUPACName,CanonicalSMILES,InChIKey,ExactMass/JSON"
    props = _get_json(prop_url, timeout=timeout).get("PropertyTable", {}).get("Properties", [])
    return {"source": "PubChem PUG REST", "formula": f, "count": len(props), "compounds": props}
