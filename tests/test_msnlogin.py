import os
import tomllib

from bibrb import msnlogin


class FakeResp:
    def __init__(self, data):
        self.data, self.headers, self.text = data, {"content-type": "application/json"}, ""

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeSession:
    """Mimics https://www.ams.org/PairKeySetup."""

    def __init__(self, customer=True):
        self.calls, self.customer = [], customer

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        cus = {"cuscode": "MABOBBON", "inst_name": "University of Bonn"} if self.customer else None
        if params and params.get("p") == 1:
            return FakeResp({"customer": cus, "device": "KEY2",
                             "already_paired": {"MABOBBON": {"pairing_days_left": 120}}})
        return FakeResp({"customer": cus, "newKey": "1", "device": "KEY1", "already_paired": {}})


def test_flow(tmp_path, monkeypatch):
    s = FakeSession()
    monkeypatch.setattr(msnlogin, "session", lambda ipv4=True: s)
    monkeypatch.setattr(msnlogin, "verify", lambda c: (True, "ok"))
    cfg = tmp_path / "config.toml"
    cfg.write_text('library = "~/Literature"\n')
    assert msnlogin.run(str(cfg), ask=lambda p: "accept") == 0
    assert tomllib.loads(cfg.read_text()) == {"library": "~/Literature", "mathscinet_cookie": "amspairing=KEY2"}
    assert oct(os.stat(cfg).st_mode & 0o777) == "0o600"
    pair_call = s.calls[-1][1]
    assert pair_call == {msnlogin.KEY_PARAM: "KEY1", "p": 1, "t": 1, "f": 1}


def test_no_accept_no_pairing(tmp_path, monkeypatch):
    s = FakeSession()
    monkeypatch.setattr(msnlogin, "session", lambda ipv4=True: s)
    cfg = tmp_path / "config.toml"
    assert msnlogin.run(str(cfg), ask=lambda p: "yes please") == 1
    assert not cfg.exists()
    assert all(c[1].get("p") != 1 for c in s.calls)          # activation never requested


def test_not_on_subscribing_network(tmp_path, monkeypatch):
    monkeypatch.setattr(msnlogin, "session", lambda ipv4=True: FakeSession(customer=False))
    assert msnlogin.run(str(tmp_path / "c.toml"), ask=lambda p: "accept") == 1
    assert not (tmp_path / "c.toml").exists()


def test_save_cookie_replaces(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('mathscinet_cookie = "old"\nviewer = "evince"\n')
    msnlogin.save_cookie("amspairing=X", str(p))
    assert tomllib.loads(p.read_text()) == {"mathscinet_cookie": "amspairing=X", "viewer": "evince"}
