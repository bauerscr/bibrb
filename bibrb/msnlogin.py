"""``bibrb --mathscinet-login``: AMS remote-access pairing, without a browser.

Does what https://www.ams.org/pairing/pair_my_device.html does in a browser:

1. ``PairKeySetup?t=1`` (from a subscribing network: VPN / sshuttle) tells which
   institution the current network belongs to and issues a device key;
2. after the user accepts the AMS Remote Access License Agreement,
   ``PairKeySetup?p=1&t=1&f=1`` activates the pairing for that key;
3. the key is what the page stores in the ``amspairing`` cookie on ``.ams.org``; bibrb
   stores ``amspairing=<key>`` as ``mathscinet_cookie`` and sends it with MathSciNet requests,
   which then work off campus while the pairing lasts.
"""

from __future__ import annotations

import json
import os
import re

import requests

from .sources import USER_AGENT
from .sources.mathscinet import MathSciNet, _IPv4Adapter

AMS = "https://www.ams.org"
PAIR_PAGE = AMS + "/pairing/pair_my_device.html"
PAIR_API = AMS + "/PairKeySetup"
KEY_PARAM = "Syw5vAzdEoHkB72FYXm7oVNx"     # the page's localStorage name, sent as parameter
COOKIE = "amspairing"

AGREEMENT = """AMS Remote Access License Agreement

You are requesting remote access of this device with the network of {inst}.
By accepting, you agree to the posted terms and conditions of use of AMS electronic
products, and you confirm that you are an authorized user as per the terms and
conditions of the signed license agreement(s) of the subscribing institution with which
you are pairing. Note that any violation of the posted terms and conditions and/or the
terms and conditions of the signed license agreement(s) will result in termination of
your remote access.
Terms: https://www.ams.org/publications/mobilepairing"""


class PairingError(Exception):
    pass


def session(ipv4: bool = True) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) {USER_AGENT}",
                      "Accept": "application/json, text/javascript, */*",
                      "Referer": PAIR_PAGE, "X-Requested-With": "XMLHttpRequest"})
    if ipv4:
        s.mount(AMS, _IPv4Adapter())
    return s


def _call(s: requests.Session, params: dict) -> dict:
    r = s.get(PAIR_API, params=params, timeout=30)
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise PairingError(f"unexpected answer from AMS ({r.headers.get('content-type')}): {r.text[:200]}")


def check(s: requests.Session) -> dict:
    """Step 1: which institution is this network?  Returns the PairKeySetup data (customer, device)."""
    try:
        s.get(PAIR_PAGE, timeout=30)          # same start as the browser (sets AMS cookies)
    except requests.RequestException:
        pass
    data = _call(s, {"t": 1})
    if not (data.get("customer") or {}).get("cuscode"):
        raise PairingError("this network is not recognised as a MathSciNet subscriber: "
                           "connect the VPN / start sshuttle and try again")
    if not data.get("device"):
        raise PairingError("AMS did not issue a device key")
    return data


def pair(s: requests.Session, device: str) -> tuple[str, int | None]:
    """Step 2 (after the user accepted the agreement): activate pairing. Returns (key, days left)."""
    data = _call(s, {KEY_PARAM: device, "p": 1, "t": 1, "f": 1})
    key = data.get("device") or device
    cus = (data.get("customer") or {}).get("cuscode")
    info = (data.get("already_paired") or {}).get(cus) or {}
    days = info.get("pairing_days_left")
    return key, days if isinstance(days, int) else None


def verify(cookie: str) -> tuple[bool, str]:
    """Search MathSciNet with the pairing cookie, bypassing an IPv4-only tunnel if possible."""
    msn = MathSciNet(cookie, ipv4=False)
    try:
        ip = msn.s.get("https://mathscinet.ams.org/mathscinet/api/app-config", timeout=20).json().get("clientIP")
        status, _, data = msn.probe()
    except Exception as ex:  # noqa: BLE001
        return False, f"test search failed: {ex}"
    via = f"from {ip}" if ip else ""
    if status == 200 and data is not None:
        return True, f"MathSciNet search works with the pairing {via}"
    return False, f"MathSciNet did not accept the pairing {via} (HTTP {status})"


def save_cookie(cookie: str, path: str):
    """Set mathscinet_cookie in the TOML config, keeping everything else; file mode 600.
    If the config is a symlink, its target is updated (the link stays)."""
    path = os.path.realpath(path)
    line = f"mathscinet_cookie = {json.dumps(cookie)}"
    text = open(path).read() if os.path.exists(path) else ""
    rx = re.compile(r"(?m)^\s*mathscinet_cookie\s*=.*$")
    if rx.search(text):
        text = rx.sub(lambda _: line, text, count=1)
    else:
        text = text + ("" if not text or text.endswith("\n") else "\n") + line + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def run(config_path: str, ipv4: bool = True, ask=input) -> int:
    s = session(ipv4)
    print("Checking network with AMS …")
    try:
        data = check(s)
    except (PairingError, requests.RequestException) as ex:
        print(f"✗ {ex}")
        return 1
    inst = data["customer"].get("inst_name") or data["customer"].get("cusname")
    print(f"✓ this network belongs to: {inst}\n")
    print(AGREEMENT.format(inst=inst))
    try:
        answer = ask("\nType 'accept' to pair bibrb with this institution: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer != "accept":
        print("not paired")
        return 1
    try:
        key, days = pair(s, data["device"])
    except (PairingError, requests.RequestException) as ex:
        print(f"✗ pairing failed: {ex}")
        return 1
    cookie = f"{COOKIE}={key}"
    save_cookie(cookie, config_path)
    print(f"✓ paired with {inst}" + (f" for {days} days" if days is not None else ""))
    print(f"  saved mathscinet_cookie to {config_path}")
    ok, msg = verify(cookie)
    print(("✓ " if ok else "? ") + msg)
    if not ok:
        print("  (if you are still on the VPN, try again after disconnecting: search with /mr in bibrb)")
    return 0
