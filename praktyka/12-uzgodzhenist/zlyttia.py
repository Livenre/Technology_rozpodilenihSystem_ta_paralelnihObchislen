"""Як репліка зливає свою версію з чужою. Крок 4 — ваш.

Версія — це dict:
    {"znach": <значення>, "ts": <час запису за годинником репліки>, "vuzol": "R1"}
Для журналу замірів `znach` — список записів {"id": "a1b2c3", "tekst": "...", "vuzol": "R1"}.

Перевірка: `python perevirka_zlyttia.py`.
"""


def obyednaty(mia, chuzha):
    """злиття множин записів за id (без втрат); для не-списків — LWW"""
    if mia is None:
        return chuzha
    if chuzha is None:
        return mia
    if isinstance(mia["znach"], list) and isinstance(chuzha["znach"], list):
        za_id = {z["id"]: z for z in mia["znach"] + chuzha["znach"]}
        novisha = max(mia, chuzha, key=lambda v: (v["ts"], v["vuzol"]))
        spysok = sorted(za_id.values(), key=lambda z: (z["tekst"], z["id"]))
        return {"znach": spysok, "ts": novisha["ts"], "vuzol": novisha["vuzol"]}
    return max(mia, chuzha, key=lambda v: (v["ts"], v["vuzol"]))
