"""Optional local capability checks and direct lookups for approved public identifiers."""
import argparse
from importlib.util import find_spec
import json
import shutil
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ENDPOINTS = {
    "crossref": "https://api.crossref.org/works/{}",
    "crossref-search": "https://api.crossref.org/works?query.title={}&rows=5",
    "openalex": "https://api.openalex.org/works/https://doi.org/{}",
    "openalex-search": "https://api.openalex.org/works?search={}&per_page=5",
    "semantic": "https://api.semanticscholar.org/graph/v1/paper/DOI:{}?fields=title,externalIds",
    "pubchem": "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{}/cids/JSON",
    "pubchem-cid": "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{}/property/MolecularFormula/JSON",
    "opsin": "https://www.ebi.ac.uk/opsin/ws/{}.json",
}


def lookup(service, public, opener=urlopen):
    if not public.strip():
        raise ValueError("公开查询不能为空")
    url = ENDPOINTS[service].format(quote(public, safe="/" if service in ("openalex","semantic","crossref") else ""))
    row = dict(service=service, url=url, status="unavailable")
    try:
        req = Request(url, headers={"Accept":"application/json", "User-Agent":"MaterialResponseInference/2.2"})
        with opener(req,timeout=15) as resp:
            if "json" not in resp.headers.get_content_type():
                return dict(row, status="unexpected_content")
            data = json.loads(resp.read(5000000))
        if service.endswith("-search"):
            items = data["results"] if service=="openalex-search" else data["message"]["items"]
            if not isinstance(items,list):
                raise ValueError("搜索结果结构异常")
            if not items:
                return dict(row, status="no_hits")
            result = [{k:v for k,v in item.items() if k in ("doi","DOI","title","URL","id","open_access")}
                      for item in items]
            valid = all(i.get("title") and (i.get("doi") or i.get("DOI") or i.get("id")) for i in result)
        elif service=="pubchem":
            result = data["IdentifierList"]["CID"]
            valid = bool(result) and all(type(i) is int for i in result)
        elif service=="pubchem-cid":
            result = data["PropertyTable"]["Properties"][0]
            valid = str(result["CID"])==public and bool(result["MolecularFormula"])
        elif service=="opsin":
            result = data
            valid = bool(result.get("stdinchikey") and result.get("smiles"))
        else:
            result = data["message"] if service=="crossref" else data
            identifier = (result["externalIds"]["DOI"] if service=="semantic" else
                          result["DOI"] if service=="crossref" else result["doi"].split("doi.org/")[-1])
            valid = identifier.lower()==public.lower() and bool(result["title"])
        if valid:
            return dict(row, status="ok", result=result)
        return dict(row,status="invalid_fields")
    except HTTPError as error:
        return dict(row, status={429:"rate_limit",401:"auth",403:"denied",404:"not_found"}.get(error.code,"http_error"),
                    http=error.code,retry_after=error.headers.get("Retry-After") if error.headers else None)
    except (OSError,ValueError,AttributeError,TypeError,IndexError,KeyError) as error:
        return dict(row, error=type(error).__name__)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("service",choices=["local",*ENDPOINTS])
    p.add_argument("--public",help="仅限已允许公开的检索内容")
    args = p.parse_args()
    if args.service=="local":
        result = {name:bool(find_spec(name)) for name in ("jsonschema","rdkit","pymupdf","pdfplumber")}
        result.update({name:bool(shutil.which(name)) for name in ("pdftotext","tesseract")})
    else:
        if not args.public or not args.public.strip():
            p.error("需要 --public 指定允许公开的内容")
        result = lookup(args.service,args.public)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result.get("status","ok")=="ok" else 1


if __name__=="__main__":
    sys.exit(main())
