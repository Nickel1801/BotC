#!/usr/bin/env python3
"""Sets-Bibliothek ohne eigenen Server: Läuft als GitHub Action.
  python3 .github/sets.py issue   nimmt ein Set aus einem neuen Issue an und legt sets/<Nr>.json ab
  python3 .github/sets.py index   erstellt sets/index.json aus allen Dateien in sets/ neu
  python3 .github/sets.py reply   antwortet im Issue und schließt es
"""
import base64, datetime, gzip, json, os, re, subprocess, sys, urllib.request, zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SETS = os.path.join(ROOT, "sets")
OUTCOME = os.environ.get("OUTCOME") or os.path.join(ROOT, ".github", "outcome.json")
CATS = {"t", "o", "r", "m", "d", "l"}
IMG = re.compile(r"^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$")
MAX_BYTES = 8_000_000
MARK = "<!-- clocktower-set -->"


def clean(v, n):
    v = "" if v is None else str(v)
    v = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", v).strip()
    return v[:n]


def unb64(t):
    t = t.strip().replace("-", "+").replace("_", "/")
    return base64.b64decode(t + "=" * (-len(t) % 4))


def decode(txt):
    t = txt.strip()
    if t.startswith("CLOCKTOWER1:"):
        d = zlib.decompressobj(31)
        raw = d.decompress(unb64(t[12:]), MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or d.unconsumed_tail:
            raise ValueError("Das Set ist entpackt zu groß.")
    elif t.startswith("CLOCKTOWER0:"):
        raw = unb64(t[12:])
    else:
        raw = t.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Das Set ist zu groß (über 8 MB).")
    return json.loads(raw.decode("utf-8"))


def clean_set(d):
    """Baut aus den hochgeladenen Daten ein sauberes Set: nur erlaubte Felder, Bilder nur als png/jpeg/webp/gif."""
    if not isinstance(d, dict) or d.get("app") != "skriptwerkstatt" or not isinstance(d.get("chars"), list):
        raise ValueError("Die Daten sind kein gültiges Set.")
    chars = []
    for c in d["chars"][:1000]:
        if not isinstance(c, dict):
            continue
        name, cat = clean(c.get("name"), 80), c.get("cat")
        if not name or cat not in CATS:
            continue
        icon, text = c.get("icon") or "", c.get("text") or ""
        chars.append({
            "name": name, "desc": clean(c.get("desc"), 600), "cat": cat,
            "fr": clean(c.get("fr"), 60) or "Importiert", "on": bool(c.get("on")),
            "icon": icon if isinstance(icon, str) and IMG.match(icon) else "",
            "text": text if isinstance(text, str) and IMG.match(text) else "",
        })
    if not chars:
        raise ValueError("Das Set enthält keine gültigen Charaktere.")
    frs = []
    for c in chars:
        if c["fr"] not in frs:
            frs.append(c["fr"])
    return {"app": "skriptwerkstatt", "v": 1, "frs": frs, "chars": chars}


def download(url):
    fake = os.environ.get("SETS_FAKE_DOWNLOAD")
    if fake:
        return open(fake, encoding="utf-8").read()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "clocktower-sets"}), timeout=60) as r:
        data = r.read(MAX_BYTES * 2 + 1)
    if len(data) > MAX_BYTES * 2:
        raise ValueError("Die Datei ist zu groß.")
    return data.decode("utf-8", "replace")


def field(body, label):
    m = re.search(r"^" + label + r":[ \t]*(.*)$", body, re.M)
    return m.group(1).strip() if m else ""


def write_outcome(ok, text, number):
    with open(OUTCOME, "w", encoding="utf-8") as f:
        json.dump({"ok": ok, "text": text, "number": number}, f, ensure_ascii=False)


def cmd_issue():
    ev = json.load(open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8"))
    issue = ev["issue"]
    number, body = issue["number"], issue.get("body") or ""
    login = clean((issue.get("user") or {}).get("login"), 60)
    if MARK not in body:
        return print("Kein Set-Issue, nichts zu tun.")
    try:
        name = clean(field(body, "Name"), 80)
        shown = clean(field(body, "Anzeigename"), 40)
        desc = clean(re.sub(r"\s+", " ", field(body, "Beschreibung")), 600)
        if not name:
            raise ValueError("Es fehlt der Name des Sets.")
        m = re.search(r"```text\s*(.*?)```", body, re.S)
        txt = (m.group(1).strip() if m else "")
        if not txt or txt == "HIER EINFÜGEN":
            urls = re.findall(r"https://github\.com/user-attachments/(?:files|assets)/[^\s)\]>\"']+", body)
            if not urls:
                raise ValueError("Es wurden keine Set-Daten gefunden. Füge sie in den Kasten ein oder hänge die Datei an.")
            txt = download(urls[0])
        data = clean_set(decode(txt))
        os.makedirs(SETS, exist_ok=True)
        entry = {
            "id": number, "name": name, "author": shown or login, "login": login, "description": desc,
            "created": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "chars": len(data["chars"]), "data": data,
        }
        with open(os.path.join(SETS, f"{number}.json"), "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False, separators=(",", ":"))
        write_outcome(True, f"Danke! Dein Set „{name}“ mit {len(data['chars'])} Charakteren ist angenommen. "
                            "Es erscheint in ein bis zwei Minuten in der Bibliothek.", number)
    except Exception as e:  # jede Ablehnung wird dem Absender erklärt
        write_outcome(False, f"Das Set konnte nicht angenommen werden: {e}", number)
        print("Abgelehnt:", e)


def cmd_index():
    rows = []
    os.makedirs(SETS, exist_ok=True)
    for fn in os.listdir(SETS):
        if not fn.endswith(".json") or fn == "index.json":
            continue
        try:
            e = json.load(open(os.path.join(SETS, fn), encoding="utf-8"))
            rows.append({k: e[k] for k in ("id", "name", "author", "login", "description", "chars", "created")})
        except Exception as ex:
            print("Übersprungen:", fn, ex)
    rows.sort(key=lambda r: r["created"], reverse=True)
    with open(os.path.join(SETS, "index.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    print(len(rows), "Sets in der Liste.")


def cmd_reply():
    if not os.path.exists(OUTCOME):
        return
    o = json.load(open(OUTCOME, encoding="utf-8"))
    n = str(o["number"])
    if os.environ.get("SETS_DRY"):
        return print("ANTWORT an Issue", n, "|", o["text"])
    subprocess.run(["gh", "issue", "comment", n, "--body", o["text"]], check=False)
    subprocess.run(["gh", "issue", "close", n, "--reason", "completed" if o["ok"] else "not planned"], check=False)


if __name__ == "__main__":
    {"issue": cmd_issue, "index": cmd_index, "reply": cmd_reply}[sys.argv[1]]()
