"""Cloudové zverejňovanie reelov na Instagram (beží v GitHub Actions každých ~15 min).

Číta instagram/plan.json. Každú položku so stavom "caka", ktorej čas (UTC) už nastal,
zverejní cez Instagram Graph API:
  1. POST /{ig_id}/media  (media_type=REELS, video_url, caption)  -> kontajner
  2. čaká, kým kontajner nemá status_code FINISHED
  3. POST /{ig_id}/media_publish (creation_id)                    -> príspevok
Výsledok zapíše späť do plan.json (stav, media_id, chyba). Workflow súbor commitne.

Premenné prostredia: IG_TOKEN (tajomstvo repozitára), IG_USER_ID, IG_API (voliteľné,
predvolene https://graph.facebook.com/v23.0).
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

PLAN = Path(__file__).with_name("plan.json")
API = os.environ.get("IG_API", "https://graph.facebook.com/v23.0").rstrip("/")
TOKEN = os.environ.get("IG_TOKEN", "")
IG_ID = os.environ.get("IG_USER_ID", "")
MAX_POKUSOV = 3
# Obal reelu = snímka s veľkým nápisom názvu (v 1,6 s je celý, odchádza od 2,6 s).
OBAL_MS = 1600


def teraz() -> datetime:
    return datetime.now(timezone.utc)


def volaj(metoda: str, cesta: str, **params) -> dict:
    params["access_token"] = TOKEN
    r = requests.request(metoda, f"{API}/{cesta}", data=params if metoda == "POST" else None,
                         params=params if metoda == "GET" else None, timeout=120)
    data = r.json() if r.content else {}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", {})
        raise RuntimeError(f"{r.status_code} {err.get('message', r.text[:300])}")
    return data


def zverejni(p: dict, len_test: bool = False) -> str:
    kont = volaj("POST", f"{IG_ID}/media", media_type="REELS", video_url=p["video_url"],
                 caption=p.get("popis", ""), share_to_feed="true",
                 thumb_offset=str(p.get("obal_ms", OBAL_MS)))["id"]
    for _ in range(60):  # max ~10 min
        time.sleep(10)
        st = volaj("GET", kont, fields="status_code,status")
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"kontajner {st.get('status_code')}: {st.get('status')}")
    else:
        raise RuntimeError("kontajner sa nespracoval do 10 minút")
    if len_test:
        return f"kontajner {kont} (nezverejnené)"
    return volaj("POST", f"{IG_ID}/media_publish", creation_id=kont)["id"]


def main() -> int:
    if "--caka" in sys.argv:  # pre workflow: 0 = niečo ešte čaká na zverejnenie
        plan = json.loads(PLAN.read_text(encoding="utf-8")) if PLAN.exists() else []
        return 0 if any(p.get("stav") in ("caka", "test") for p in plan) else 1
    if not TOKEN or not IG_ID:
        print("Chýba IG_TOKEN alebo IG_USER_ID.")
        return 1
    plan = json.loads(PLAN.read_text(encoding="utf-8")) if PLAN.exists() else []
    zmena = False
    for p in plan:
        if p.get("stav") == "test":  # skúška: kontajner sa vytvorí, ale nezverejní
            try:
                p["vysledok"] = zverejni(p, len_test=True)
                p["stav"] = "test_ok"
            except Exception as e:  # noqa: BLE001
                p["stav"], p["chyba"] = "test_chyba", str(e)[:400]
            print(f"Test {p['id']}: {p['stav']}")
            zmena = True
            continue
        if p.get("stav") != "caka":
            continue
        cas = datetime.fromisoformat(p["cas_utc"].replace("Z", "+00:00"))
        if cas > teraz():
            continue
        print(f"Zverejňujem {p['id']} (plán {p['cas_utc']})")
        try:
            p["media_id"] = zverejni(p)
            p["stav"] = "zverejnene"
            p["zverejnene_utc"] = teraz().strftime("%Y-%m-%dT%H:%M:%SZ")
            p.pop("chyba", None)
            print(f"  hotovo, media_id {p['media_id']}")
        except Exception as e:  # noqa: BLE001
            p["pokusy"] = p.get("pokusy", 0) + 1
            p["chyba"] = str(e)[:400]
            if p["pokusy"] >= MAX_POKUSOV:
                p["stav"] = "chyba"
            print(f"  CHYBA ({p['pokusy']}/{MAX_POKUSOV}): {e}")
        zmena = True
    if zmena:
        PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
