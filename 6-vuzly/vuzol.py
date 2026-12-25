"""Вузол кластера з виборами координатора (алгоритм задираки) та кворумною реплікацією (CP).

    python vuzol.py --imya C
    python vuzol.py --imya C --merezha-ms 5
"""

import argparse
import json
import socket
import sys
import threading
import time

HOST = "127.0.0.1"
# Ім'я вузла -> (пріоритет, TCP-порт). Старший пріоритет перемагає на виборах.
KLASTER = {
    "A": (1, 50101),
    "B": (2, 50102),
    "C": (3, 50103),
}


def nadislaty(port, povidomlennia, taimaut=0.35):
    """Надіслати одне JSON-повідомлення по TCP і повернути відповідь (або None)."""
    try:
        with socket.create_connection((HOST, port), timeout=taimaut) as s:
            s.settimeout(taimaut)
            with s.makefile("rwb") as f:
                f.write((json.dumps(povidomlennia, ensure_ascii=False) + "\n").encode("utf-8"))
                f.flush()
                ryadok = f.readline()
                return json.loads(ryadok.decode("utf-8")) if ryadok else None
    except (OSError, ValueError):
        return None


def rozislaty_paralelno(tsili, povidomlennia, taimaut=0.35):
    """Одночасно надіслати повідомлення кільком вузлам і зібрати відповіді."""
    vidpovidi = {}
    zamok = threading.Lock()

    def odyn(imya, port):
        v = nadislaty(port, povidomlennia, taimaut=taimaut)
        with zamok:
            vidpovidi[imya] = v

    potoky = [threading.Thread(target=odyn, args=(n, p), daemon=True) for n, p in tsili]
    for t in potoky:
        t.start()
    for t in potoky:
        t.join()
    return vidpovidi


class Vuzol:
    def __init__(self, imya, puls_s=0.3, taimaut_s=1.2, merezha_ms=0.0):
        self.imya = imya
        self.prioritet, self.port = KLASTER[imya]
        self.puls_s = puls_s
        self.taimaut_s = taimaut_s
        self.merezha_ms = merezha_ms
        self.kvorum = len(KLASTER) // 2 + 1  # більшість: 2 з 3 (CP)

        self.koordynator = None
        self.ostannii_puls = time.monotonic()
        self.vybory_trivaiut = False
        self.zhurnal = []          # [{"nomer": 1, "id": "...", "tekst": "...", "lider": "C"}]
        self.id_v_zhurnali = {}    # id -> nomer (захист від дублікатів)

        self.stan_zamok = threading.Lock()   # захист стану в пам'яті (без мережевих викликів)
        self.zapys_zamok = threading.Lock()  # послідовна нумерація задач на координаторі

    def druk(self, tekst):
        chas = time.strftime("%H:%M:%S")
        print(f"[{self.imya} {chas}] {tekst}", flush=True)

    def susidy(self):
        return [(n, port) for n, (_, port) in KLASTER.items() if n != self.imya]

    def starshi(self):
        return [(n, port) for n, (pr, port) in KLASTER.items() if pr > self.prioritet]

    # ------------------------------------------------------------ синхронізація журналу

    def synkhronizuvaty(self):
        """Підтягнути найдовший журнал від живих сусідів (після рестарту або перед лідерством)."""
        vidpovidi = rozislaty_paralelno(self.susidy(), {"typ": "dai_zhurnal"})
        naidovshyi = None
        for v in vidpovidi.values():
            if v and v.get("ok"):
                zh = v["zhurnal"]
                if naidovshyi is None or len(zh) > len(naidovshyi):
                    naidovshyi = zh
        if naidovshyi is None:
            return
        with self.stan_zamok:
            if len(naidovshyi) > len(self.zhurnal):
                self.zhurnal = list(naidovshyi)
                self.id_v_zhurnali = {z["id"]: z["nomer"] for z in self.zhurnal}
                self.druk(f"синхронізовано журнал: {len(self.zhurnal)} зап.")

    # ------------------------------------------------------------ алгоритм задираки

    def vybory(self, prychyna=""):
        with self.stan_zamok:
            if self.vybory_trivaiut:
                return
            self.vybory_trivaiut = True
        try:
            self.druk(f"вибори ({prychyna})")
            tsili = self.starshi()
            vidpovidi = rozislaty_paralelno(tsili, {"typ": "vybory", "vid": self.imya}, taimaut=0.35)
            zhyvi_starshi = [n for n, v in vidpovidi.items() if v and v.get("ok")]

            if zhyvi_starshi:
                self.druk(f"старші відповіли OK ({', '.join(zhyvi_starshi)}) — поступаюся")
                with self.stan_zamok:
                    self.ostannii_puls = time.monotonic()
                return

            # Ніхто зі старших не відповів — стаємо координатором
            self.synkhronizuvaty()
            with self.stan_zamok:
                staryi = self.koordynator
                self.koordynator = self.imya
                self.ostannii_puls = time.monotonic()
                kilkist = len(self.zhurnal)
            if staryi != self.imya:
                self.druk(f"👑 я новий координатор (журнал: {kilkist} зап.)")
            rozislaty_paralelno(self.susidy(), {"typ": "koordynator", "vid": self.imya})
        finally:
            with self.stan_zamok:
                self.vybory_trivaiut = False

    def zapustyty_vybory_fonom(self, prychyna):
        threading.Thread(target=self.vybory, args=(prychyna,), daemon=True).start()

    # ------------------------------------------------------------ обробка клієнтських задач (CP)

    def obrobyty_zadachu(self, msg):
        with self.zapys_zamok:
            with self.stan_zamok:
                if self.koordynator != self.imya:
                    return {"ok": False, "chomu": "ne_koordynator", "koordynator": self.koordynator}
                id_z = msg["id"]
                if id_z in self.id_v_zhurnali:
                    return {
                        "ok": True,
                        "nomer": self.id_v_zhurnali[id_z],
                        "koordynator": self.imya,
                        "duplikat": True,
                        "kvorum": self.kvorum,
                    }
                zapys = {
                    "nomer": len(self.zhurnal) + 1,
                    "id": id_z,
                    "tekst": msg.get("tekst", ""),
                    "lider": self.imya,
                }

            # Реплікуємо запис сусідам і чекаємо кворум більшості (2 з 3)
            vidpovidi = rozislaty_paralelno(
                self.susidy(),
                {"typ": "replika", "vid": self.imya, "zapys": zapys},
                taimaut=0.35,
            )
            pidtverdzhen = 1 + sum(1 for v in vidpovidi.values() if v and v.get("ok"))

            if pidtverdzhen < self.kvorum:
                prychyny = [v.get("chomu") for v in vidpovidi.values() if v and not v.get("ok")]
                if prychyny:
                    self.synkhronizuvaty()
                    self.zapustyty_vybory_fonom("конфлікт лідерства")
                self.druk(f"❌ немає кворуму ({pidtverdzhen}/{len(KLASTER)}) — запис #{zapys['nomer']} відхилено (CP)")
                return {"ok": False, "chomu": "nemaie_kvorumu", "pidtverdzhen": pidtverdzhen}

            with self.stan_zamok:
                if self.koordynator != self.imya or zapys["nomer"] != len(self.zhurnal) + 1:
                    return {"ok": False, "chomu": "zmina_koordynatora"}
                self.zhurnal.append(zapys)
                self.id_v_zhurnali[zapys["id"]] = zapys["nomer"]

            return {
                "ok": True,
                "nomer": zapys["nomer"],
                "koordynator": self.imya,
                "duplikat": False,
                "kvorum": pidtverdzhen,
            }

    # ------------------------------------------------------------ обробка всіх повідомлень

    def obrobyty(self, msg):
        if self.merezha_ms > 0:
            time.sleep(self.merezha_ms / 1000.0)

        typ = msg.get("typ")

        if typ == "puls":
            vid = msg["vid"]
            if KLASTER[vid][0] < self.prioritet:
                # Ожили після заморозки, а лідером став молодший вузол — забираємо координацію
                self.druk(f"пульс від молодшого {vid} — запускаю вибори")
                self.zapustyty_vybory_fonom(f"молодший лідер {vid}")
                return {"ok": False, "chomu": "ya_starshyi"}
            with self.stan_zamok:
                self.koordynator = vid
                self.ostannii_puls = time.monotonic()
            return {"ok": True}

        if typ == "vybory":
            self.zapustyty_vybory_fonom(f"запит від {msg['vid']}")
            return {"ok": True, "vid": self.imya}

        if typ == "koordynator":
            vid = msg["vid"]
            if KLASTER[vid][0] < self.prioritet:
                self.zapustyty_vybory_fonom(f"молодший оголосив себе ({vid})")
                return {"ok": False, "chomu": "ya_starshyi"}
            with self.stan_zamok:
                staryi = self.koordynator
                self.koordynator = vid
                self.ostannii_puls = time.monotonic()
            if staryi != vid:
                self.druk(f"новий координатор → {vid}")
            return {"ok": True}

        if typ == "dai_zhurnal":
            with self.stan_zamok:
                return {"ok": True, "zhurnal": list(self.zhurnal)}

        if typ == "replika":
            vid = msg["vid"]
            zapys = msg["zapys"]
            treba_synkh = False
            with self.stan_zamok:
                if self.koordynator != vid:
                    return {"ok": False, "chomu": f"mii_koordynator_{self.koordynator}"}
                if zapys["id"] in self.id_v_zhurnali:
                    return {"ok": True}
                if zapys["nomer"] == len(self.zhurnal) + 1:
                    self.zhurnal.append(zapys)
                    self.id_v_zhurnali[zapys["id"]] = zapys["nomer"]
                    return {"ok": True}
                if zapys["nomer"] > len(self.zhurnal) + 1:
                    treba_synkh = True
                else:
                    return {"ok": False, "chomu": "konflikt_nomera"}
            if treba_synkh:
                self.synkhronizuvaty()
                with self.stan_zamok:
                    if zapys["id"] in self.id_v_zhurnali:
                        return {"ok": True}
                    if zapys["nomer"] == len(self.zhurnal) + 1:
                        self.zhurnal.append(zapys)
                        self.id_v_zhurnali[zapys["id"]] = zapys["nomer"]
                        return {"ok": True}
            return {"ok": False, "chomu": "konflikt_nomera"}

        if typ == "zadacha":
            return self.obrobyty_zadachu(msg)

        if typ == "stan":
            with self.stan_zamok:
                return {
                    "ok": True,
                    "imya": self.imya,
                    "prioritet": self.prioritet,
                    "koordynator": self.koordynator,
                    "zapysiv": len(self.zhurnal),
                    "ostannii": self.zhurnal[-1]["nomer"] if self.zhurnal else 0,
                }

        return {"ok": False, "chomu": f"невідомий тип {typ!r}"}

    # ------------------------------------------------------------ фонові цикли й сервер

    def tsikl_pulsu(self):
        while True:
            time.sleep(self.puls_s)
            with self.stan_zamok:
                ya_lider = (self.koordynator == self.imya)
            if ya_lider:
                rozislaty_paralelno(self.susidy(), {"typ": "puls", "vid": self.imya}, taimaut=0.25)

    def tsikl_storozha(self):
        while True:
            time.sleep(0.15)
            with self.stan_zamok:
                if self.koordynator == self.imya or self.vybory_trivaiut:
                    continue
                tysha = time.monotonic() - self.ostannii_puls
            if tysha >= self.taimaut_s:
                self.zapustyty_vybory_fonom(f"немає пульсу {tysha:.1f} с")

    def obrobyty_klienta(self, conn):
        try:
            with conn, conn.makefile("rwb") as f:
                ryadok = f.readline()
                if not ryadok:
                    return
                vidpovid = self.obrobyty(json.loads(ryadok.decode("utf-8")))
                f.write((json.dumps(vidpovid, ensure_ascii=False) + "\n").encode("utf-8"))
                f.flush()
        except (OSError, ValueError):
            pass

    def zapustyty(self):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST, self.port))
        s.listen(32)
        dodatok = f" · мережа +{self.merezha_ms:g} мс" if self.merezha_ms > 0 else ""
        self.druk(f"слухаю :{self.port} (пріоритет {self.prioritet}, кворум {self.kvorum}/3){dodatok}")

        threading.Thread(target=self.tsikl_pulsu, daemon=True).start()
        threading.Thread(target=self.tsikl_storozha, daemon=True).start()

        def pochatkovi_vybory():
            time.sleep(0.25)
            self.synkhronizuvaty()
            with self.stan_zamok:
                lider_ye = self.koordynator is not None and KLASTER[self.koordynator][0] >= self.prioritet
            if not lider_ye:
                self.vybory("старт вузла")


        threading.Thread(target=pochatkovi_vybory, daemon=True).start()

        while True:
            conn, _ = s.accept()
            threading.Thread(target=self.obrobyty_klienta, args=(conn,), daemon=True).start()


def main():
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    p = argparse.ArgumentParser()
    p.add_argument("--imya", required=True, choices=list(KLASTER))
    p.add_argument("--puls", type=float, default=0.3)
    p.add_argument("--taimaut", type=float, default=1.2)
    p.add_argument("--merezha-ms", type=float, default=0.0)
    a = p.parse_args()
    Vuzol(a.imya, puls_s=a.puls, taimaut_s=a.taimaut, merezha_ms=a.merezha_ms).zapustyty()


if __name__ == "__main__":
    main()
