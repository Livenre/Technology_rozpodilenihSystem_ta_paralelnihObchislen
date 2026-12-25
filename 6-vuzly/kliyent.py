"""Клієнт кластера: стан вузлів, потік задач із переживанням відмови та замір ціни мережі.

    python kliyent.py stan
    python kliyent.py potik --kilkist 40 --interval 0.3
    python kliyent.py zamir --kilkist 100
"""

import argparse
import collections
import json
import sys
import time
import uuid

from vuzol import KLASTER, nadislaty

PORIADOK = sorted(KLASTER, key=lambda n: KLASTER[n][0], reverse=True)  # ['C', 'B', 'A']


def pokazaty_stan():
    print(f"{'вузол':<7}{'пріор.':<8}{'стан':<14}{'координатор':<14}{'записів':>8}{'останній':>10}")
    zhurnaly = []
    for imya in sorted(KLASTER):
        pr, port = KLASTER[imya]
        v = nadislaty(port, {"typ": "stan"}, taimaut=0.4)
        if not v:
            print(f"{imya:<7}{pr:<8}{'НЕДОСТУПНИЙ':<14}{'—':<14}{'—':>8}{'—':>10}")
        else:
            koord = v["koordynator"] or "—"
            marka = " 👑" if koord == imya else ""
            print(f"{imya:<7}{pr:<8}{'живий':<14}{koord + marka:<14}{v['zapysiv']:>8}{v['ostannii']:>10}")
            zhurnaly.append(v["zapysiv"])
    if zhurnaly and len(set(zhurnaly)) == 1:
        print(f"✔ усі живі вузли ({len(zhurnaly)}) узгоджені: по {zhurnaly[0]} зап.")
    elif zhurnaly:
        print(f"⏳ журнали різняться: {zhurnaly}")


def nadislaty_zadachu(id_z, tekst, vidomyi_lider=None, maks_chekaty=8.0):
    """Надсилати задачу до успіху, автоматично перемикаючись на нового координатора."""
    pochatok = time.monotonic()
    sprob = 0
    lider = vidomyi_lider
    ostannya_pomylka = None

    while time.monotonic() - pochatok < maks_chekaty:
        kandydaty = [lider] + [n for n in PORIADOK if n != lider] if lider in KLASTER else list(PORIADOK)
        for imya in kandydaty:
            sprob += 1
            v = nadislaty(KLASTER[imya][1], {"typ": "zadacha", "id": id_z, "tekst": tekst}, taimaut=0.4)
            if not v:
                ostannya_pomylka = f"{imya} недоступний"
                continue
            if v.get("ok"):
                return v, time.monotonic() - pochatok, sprob
            ostannya_pomylka = v.get("chomu")
            if v.get("chomu") == "ne_koordynator" and v.get("koordynator") in KLASTER:
                lider = v["koordynator"]
                break
        time.sleep(0.15)
    return None, time.monotonic() - pochatok, sprob, ostannya_pomylka


def rezhym_potik(kilkist, interval):
    zapusk = uuid.uuid4().hex[:6]
    lider = None
    obsluzhyly = collections.Counter()
    nomery = []
    vidnovlennya = []
    vtracheno = 0

    print(f"потік задач (запуск {zapusk}, інтервал {interval} с) — Ctrl+C для зупинки")
    try:
        i = 0
        while kilkist == 0 or i < kilkist:
            i += 1
            id_z = f"{zapusk}-{i:03d}"
            rez = nadislaty_zadachu(id_z, f"задача {i}", vidomyi_lider=lider)
            if rez[0] is None:
                _, chas, sprob, prychyna = rez
                vtracheno += 1
                print(f"  ❌ задача {i:02d}: відмова за {chas:.2f} с ({prychyna}) — немає кворуму або координатора")
            else:
                v, chas, sprob = rez
                poperednii = lider
                lider = v["koordynator"]
                obsluzhyly[lider] += 1
                nomery.append(v["nomer"])
                if poperednii and poperednii != lider:
                    vidnovlennya.append((poperednii, lider, chas))
                    print(f"  ⚡ зміна координатора {poperednii} → {lider} за {chas:.2f} с (спроб: {sprob})")
                elif chas >= 0.6:
                    vidnovlennya.append((lider, lider, chas))
                    print(f"  ⚡ координатор {lider} відновився за {chas:.2f} с (спроб: {sprob})")
                dup = " (дублікат відкинуто)" if v.get("duplikat") else ""
                print(f"  #{v['nomer']:03d}  ← {lider} (кворум {v['kvorum']}/3, {chas*1000:5.0f} мс){dup}")
            if kilkist == 0 or i < kilkist:
                time.sleep(interval)
    except KeyboardInterrupt:
        print("\nзупинено користувачем")

    unikalni = len(set(nomery))
    duplikativ = len(nomery) - unikalni
    propuskiv = (max(nomery) - min(nomery) + 1 - unikalni) if nomery else 0
    print("\n--- підсумок потоку ---")
    print(f"підтверджено: {len(nomery)} · втрачено: {vtracheno} · дублікатів: {duplikativ} · пропусків у нумерації: {propuskiv}")
    print("обслужили: " + " · ".join(f"{k}: {v}" for k, v in sorted(obsluzhyly.items())))
    for z, na, t in vidnovlennya:
        print(f"відновлення ({z} → {na}): {t:.2f} с")


def rezhym_zamir(kilkist):
    # 1. Локальний варіант у пам'яті (без мережі та реплікації)
    lokalnyi_zhurnal = []
    t0 = time.perf_counter()
    for i in range(1, kilkist + 1):
        zapys = {"nomer": i, "id": f"loc-{i}", "tekst": f"задача {i}", "lider": "local"}
        _ = json.dumps(zapys, ensure_ascii=False)
        lokalnyi_zhurnal.append(zapys)
    t_lok = (time.perf_counter() - t0) * 1000.0

    # 2. Кластерний варіант: 3 вузли по TCP + кворумна реплікація
    zapusk = uuid.uuid4().hex[:6]
    lider = None
    t0 = time.perf_counter()
    for i in range(1, kilkist + 1):
        rez = nadislaty_zadachu(f"b-{zapusk}-{i}", f"задача {i}", vidomyi_lider=lider)
        if rez[0] is None:
            sys.exit(f"❌ кластер недоступний на задачі {i}")
        lider = rez[0]["koordynator"]
    t_klaster = (time.perf_counter() - t0) * 1000.0

    print(f"замір на {kilkist} задачах:")
    print(f"  локально (1 процес, без мережі): {t_lok:8.2f} мс  ({t_lok / kilkist:.3f} мс/задачу)")
    print(f"  кластер (3 вузли, TCP + кворум): {t_klaster:8.2f} мс  ({t_klaster / kilkist:.3f} мс/задачу)")
    print(f"  ціна мережі й реплікації:        ×{t_klaster / max(t_lok, 0.001):.0f} повільніше (+{(t_klaster - t_lok) / kilkist:.2f} мс/задачу)")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except Exception:
        pass
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="rezhym", required=True)
    sub.add_parser("stan")
    p_pot = sub.add_parser("potik")
    p_pot.add_argument("--kilkist", type=int, default=40)
    p_pot.add_argument("--interval", type=float, default=0.3)
    p_zam = sub.add_parser("zamir")
    p_zam.add_argument("--kilkist", type=int, default=100)
    a = p.parse_args()

    if a.rezhym == "stan":
        pokazaty_stan()
    elif a.rezhym == "potik":
        rezhym_potik(a.kilkist, a.interval)
    elif a.rezhym == "zamir":
        rezhym_zamir(a.kilkist)


if __name__ == "__main__":
    main()
