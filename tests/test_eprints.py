from bibrb import eprints as E
from bibrb.bibfile import parse_entry
from bibrb.config import Config
from bibrb.core import Core
from bibrb.lookup import RateLimit
from bibrb.sources import Hit


class R:
    def __init__(self, data):
        self.data, self.status_code, self.headers = data, 200, {"content-type": "application/json"}

    def json(self):
        return self.data


class FakeMsn:
    def __init__(self):
        self.queries = []
        self.s = self

    def get(self, url, params=None, **kw):
        self.queries.append(params["query"])
        return R({"results": [{"mrnumber": 4914062, "details": {"pubMatchesArxiv": ["2310.04609v2"]}},
                              {"mrnumber": 2350436, "details": {"pubMatchesArxiv": None}}]})


def test_msn_matches_batches():
    m = FakeMsn()
    out = E.msn_matches(m, [str(i) for i in range(250)], batch=100)
    assert len(m.queries) == 3 and m.queries[0].startswith("mr:(0 OR 1 OR 2")
    assert out == {"4914062": "2310.04609"}                    # version stripped


def test_arxiv_search_match():
    e = parse_entry("@Article{K,\n  author = {Adams, Stefan and Koteck{\\'y}, Roman},\n"
                    "  title = {Strict convexity of the surface tension},\n  year = {2016},\n}")
    good = Hit("arxiv", "1606.09541", "Strict Convexity of the Surface Tension", ["Adams, Stefan"], "2016",
               arxiv="1606.09541", extra={"primaryclass": "math-ph"})
    other = Hit("arxiv", "9999.00001", "Strict convexity of the surface tension", ["Someone, Else"], "2016",
                arxiv="9999.00001")
    p = E.search_one(e, lambda q: [other, good], RateLimit(0))
    assert (p.status, p.arxiv, p.primaryclass) == ("found", "1606.09541", "math-ph")
    assert E.search_one(e, lambda q: [other], RateLimit(0)).status == "none"
    assert not E.worth_arxiv_search(parse_entry("@Article{O,\n  title = {T},\n  year = {1975},\n}"))


def test_add_eprints(tmp_path):
    (tmp_path / "papers.bib").write_text("@Article{MR1,\n  title = {T},\n  mrnumber = {1},\n}\n\n"
                                         "@Article{MR2,\n  title = {U},\n  eprint = {1111.1111},\n}\n")
    c = Core(Config(library=str(tmp_path), folders=[]))
    assert c.add_eprints({"MR1": ("2310.04609", "math.PR"), "MR2": ("2222.2222", "")}) == 1
    e = c.bib.by_key["MR1"]
    assert (e.get("eprint"), e.get("archiveprefix"), e.get("primaryclass")) == ("2310.04609", "arXiv", "math.PR")
    assert c.bib.by_key["MR2"].get("eprint") == "1111.1111"                 # existing id untouched
