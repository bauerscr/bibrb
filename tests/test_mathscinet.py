import socket

from bibrb.sources.mathscinet import MathSciNet, _IPv4Adapter, parse_lookup_query, parse_results

SAMPLE = {"total": 2, "results": [
    {"mrnumber": 4914062, "titles": {"title": "Kawasaki dynamics"},
     "details": {"pubMatchesArxiv": ["2310.04609"], "status": "POOL"}, "arxiv": {"arxivId": None},
     "reviewer": {"reviewers": [{"authId": 1206247, "rvrCode": 149728}]}},
    {"mrnumber": 2350436, "details": None, "arxiv": None},
]}


def test_parse_results():
    assert parse_results(SAMPLE) == [{"mrnumber": 4914062, "arxiv": "2310.04609"},
                                     {"mrnumber": 2350436, "arxiv": ""}]
    assert parse_results({"results": [], "total": 0}) == []


def test_ipv4_adapter_mounted():
    m = MathSciNet()
    assert isinstance(m.s.get_adapter("https://mathscinet.ams.org/mathscinet/api/x"), _IPv4Adapter)
    assert not isinstance(m.s.get_adapter("https://arxiv.org/"), _IPv4Adapter)
    assert not isinstance(MathSciNet(ipv4=False).s.get_adapter("https://mathscinet.ams.org/"), _IPv4Adapter)


def test_ipv4_adapter_skips_ipv6(monkeypatch):
    """An IPv6 address cannot be reached from an IPv4 source: urllib3 moves on to the IPv4 address."""
    srv = socket.socket(socket.AF_INET)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    real = socket.getaddrinfo

    def fake(host, *a, **k):
        if host == "dual.test":
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        return real(host, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    import urllib3
    pool = urllib3.HTTPConnectionPool("dual.test", port, source_address=("0.0.0.0", 0), retries=False, timeout=2)
    conn = pool._new_conn()
    conn.connect()
    assert conn.sock.family == socket.AF_INET
    conn.close()
    srv.close()


def test_lookup_query():
    assert parse_lookup_query("au:Bauerschmidt ti:Kawasaki y:2025") == {"au": "Bauerschmidt", "ti": "Kawasaki", "year": "2025"}


def test_offline_errors_are_readable(monkeypatch):
    import requests
    from bibrb.sources import friendly_error

    def offline(*a, **k):
        raise requests.exceptions.ConnectionError("HTTPSConnectionPool(host=...): Max retries exceeded")
    m = MathSciNet()
    monkeypatch.setattr(m.s, "get", offline)
    try:
        m.search("au:Bauerschmidt ti:Kawasaki")
        assert False, "should raise"
    except requests.exceptions.ConnectionError as ex:          # no silent fall-back to MR Lookup
        assert friendly_error(ex, "MathSciNet") == "cannot reach MathSciNet: no internet connection?"
    r = requests.Response()
    r.status_code = 429
    assert friendly_error(requests.exceptions.HTTPError(response=r), "arXiv") == \
        "arXiv: too many requests, wait a minute (HTTP 429)"
    assert "did not answer in time" in friendly_error(requests.exceptions.ReadTimeout(), "arXiv")
