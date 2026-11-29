# -*- coding: utf-8 -*-
"""Lunghezza lungo una curva <-> parametro della curva (senza API Revit).

Serve per le facciate su curve il cui parametro non va con la lunghezza (l'ellisse): dai
punti campionati lungo la curva si costruisce la tabella delle lunghezze cumulate e si
passa dall'una all'altro per interpolazione lineare. Per rette e archi non serve: il
parametro normalizzato e' gia' proporzionale alla lunghezza.

    campioni = [(t, x, y), ...]   # t crescente da 0 a 1 (parametro normalizzato)
"""
from __future__ import division

import math


class PercorsoErrore(ValueError):
    pass


class Percorso(object):
    def __init__(self, campioni):
        campioni = sorted((float(t), float(x), float(y)) for t, x, y in campioni)
        if len(campioni) < 2:
            raise PercorsoErrore(u"Servono almeno due punti della curva.")
        self.t = [campioni[0][0]]
        self.s = [0.0]
        for (t0, x0, y0), (t1, x1, y1) in zip(campioni, campioni[1:]):
            if t1 - t0 <= 0:
                continue
            self.t.append(t1)
            self.s.append(self.s[-1] + math.hypot(x1 - x0, y1 - y0))
        if self.s[-1] <= 0:
            raise PercorsoErrore(u"La curva non ha lunghezza.")
        self.lunghezza = self.s[-1]

    @staticmethod
    def _interpola(da, a, v):
        """Il valore di a che corrisponde a v nella lista crescente da (bisezione)."""
        if v <= da[0]:
            return a[0]
        if v >= da[-1]:
            return a[-1]
        lo, hi = 0, len(da) - 1
        while hi - lo > 1:
            m = (lo + hi) // 2
            if da[m] <= v:
                lo = m
            else:
                hi = m
        f = (v - da[lo]) / (da[hi] - da[lo]) if da[hi] > da[lo] else 0.0
        return a[lo] + f * (a[hi] - a[lo])

    def parametro(self, s):
        """Il parametro normalizzato del punto a lunghezza s dall'inizio."""
        return self._interpola(self.s, self.t, s)

    def ascissa(self, t):
        """La lunghezza dall'inizio del punto di parametro t."""
        return self._interpola(self.t, self.s, t)


def campiona(punto, n=256):
    """[(t, x, y)] di n + 1 punti, con punto(t) -> (x, y) e t da 0 a 1."""
    out = []
    for i in range(n + 1):
        t = i / n
        x, y = punto(t)
        out.append((t, x, y))
    return out
