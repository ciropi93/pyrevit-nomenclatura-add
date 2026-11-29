# -*- coding: utf-8 -*-
"""Prova in Revit degli schemi di facciata pronti (per lo sviluppo).

La chiama l'indirizzo di pyRevit Routes registrato in startup.py:
http://localhost:48884/cdv-tools/facciate/prova/
  ?nome=A-B alternato          uno schema solo
  &lunghezza=12000&altezza=7000   misure del muro di prova (mm)
  &tieni=1                     lascia i muri di prova nel progetto (se no si annulla tutto)
  &curva=arco|ellisse          muri di prova curvi (arco di raggio 8 m, mezza ellisse) con lo
                               sviluppo uguale alla lunghezza
  &aggiorna=1                  dopo il ritmo stira il muro e lo aggiorna (come Aggiorna facciata),
                               poi fa un secondo muro dello stesso tipo e riapplica il ritmo al
                               primo: il secondo deve seguirlo (il ritmo sta nel tipo)
  ?aggiorna=progetto           rifa' Aggiorna facciata su ogni facciata CDV del progetto e
                               dice errori e differenze (poi annulla)
  ?casi=1                      casi limite (muri girati, offset, livelli vicini, ritagli, curve,
                               gruppi, tipi con montanti...); &solo=girato,curvo per alcuni
  ?orientamento=1              da che parte e' "fuori" su muri dritti e curvi (faccia esterna
                               vera di un muro di base, Orientation, tangente a meta')
  ?selezione=1                 dice cosa vede il tool nelle curtain wall selezionate
  ?finestra=1                  costruisce la finestra per ogni schema (senza mostrarla), ne
                               percorre i passi e simula clic, assegna, unisci e separa
  ?finestra=foto&nome=...      salva le immagini dei passi della finestra (cartella temporanea)
Nel progetto aperto crea un muro di prova per schema (col primo tipo di facciata continua e
un livello in piu' a 3500 mm se serve), applica lo schema e confronta cosa c'e' in Revit con
cio' che dice ritmo.calcola: linee, segmenti tolti, montanti e tipo di ogni pannello.
Ricarica i moduli a ogni chiamata, cosi' le modifiche al codice valgono senza ricaricare pyRevit.
"""
from __future__ import division

import os
import tempfile
import traceback

_MODULI = (u"ritmo", u"schema", u"catalogo", u"anteprima", u"percorso", u"revit_facciata", u"ui", u"comandi")


def _ricarica():
    import sys
    try:
        from importlib import reload as ricarica
    except ImportError:                     # IronPython 2.7
        import __builtin__
        ricarica = __builtin__.reload
    for nome in _MODULI:
        m = sys.modules.get(u"facciate." + nome)
        if m is not None:
            ricarica(m)


def da_route(uiapp, query):
    if not hasattr(query, u"get"):
        query = {}

    def uno(chiave):
        v = query.get(chiave)
        return (v[0] if v else None) if isinstance(v, list) else v
    _ricarica()
    nome = uno(u"nome")
    if uno(u"finestra") == u"1":
        return {u"finestra": prova_finestra(nomi=[nome] if nome else None)}
    if uno(u"finestra") == u"foto":
        return {u"foto": foto_finestra(nome or u"Parapetto continuo")}
    uidoc = uiapp.ActiveUIDocument
    if uidoc is None or uidoc.Document.IsFamilyDocument:
        return {u"errore": u"apri un progetto"}
    if uno(u"orientamento") == u"1":
        return {u"orientamento": orientamento(uidoc.Document)}
    if uno(u"casi") == u"1":
        solo = uno(u"solo")
        return {u"casi": casi(uidoc.Document, solo.split(u",") if solo else None)}
    if uno(u"parametri") == u"1":
        return {u"parametri": _tutti_parametri(uidoc.Document)}
    if uno(u"aggiorna") == u"comando":
        return {u"comando": aggiorna_comando(uidoc)}
    if uno(u"aggiorna") == u"progetto":
        return {u"progetto": aggiorna_progetto(uidoc.Document)}
    if uno(u"selezione") == u"1":
        return {u"selezione": guarda_selezione(uidoc)}
    return {u"preset": prova(uidoc.Document, nomi=[nome] if nome else None,
                             lunghezza=float(uno(u"lunghezza") or 12000),
                             altezza=float(uno(u"altezza") or 7000),
                             tieni=uno(u"tieni") == u"1",
                             aggiorna=uno(u"aggiorna") == u"1", curva=uno(u"curva"))}


def _parametri_tipo(doc, tipo):
    """I parametri del tipo che il tool usa, col valore: per controllare le ipotesi su
    quale parametro e' delle linee verticali."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    out = {}
    for n in RV._LAYOUT + RV._MONTANTI_INTERNI + (u"AUTO_PANEL_WALL",):
        p = RV._param(tipo, n)
        if p is None:
            out[n] = None
        elif p.StorageType == DB.StorageType.ElementId:
            el = doc.GetElement(p.AsElementId())
            out[n] = u"%s = %s" % (p.Definition.Name, RV.chiave_tipo(el) if el is not None else u"-")
        else:
            out[n] = u"%s = %s" % (p.Definition.Name, p.AsValueString() or p.AsInteger())
    return out


def guarda_selezione(uidoc):
    from facciate import revit_facciata as RV
    from facciate import schema as S
    doc = uidoc.Document
    out = []
    for muro in RV.facciate_selezionate(uidoc):
        voce = {u"muro": RV.chiave_id(muro.Id), u"tipo": RV.nome_el(muro.WallType),
                u"parametri_tipo": _parametri_tipo(doc, muro.WallType)}
        try:
            fac = RV.leggi(doc, muro)
            voce.update(lunghezza=round(fac.lunghezza, 1), altezza=round(fac.altezza, 1),
                        da_fine=fac.da_fine,
                        livelli=[round(q) for q in fac.quote_livelli if 0 < q < fac.altezza])
            voce[u"linee"] = _linee_trovate(doc, muro.CurtainGrid, fac)
        except Exception as ex:
            voce[u"errore"] = u"%s" % ex
        s = RV.schema_salvato(muro)
        voce[u"schema"] = S.descrizione(s) if s else None
        out.append(voce)
    return out or u"nessuna curtain wall selezionata"


def _tutti_parametri(doc):
    """Tutti i parametri dei tipi di facciata continua, col BuiltInParameter."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    out = {u"versione": doc.Application.VersionNumber}
    for t in list(DB.FilteredElementCollector(doc).OfClass(DB.WallType)) + list(
            DB.FilteredElementCollector(doc).OfClass(DB.MullionType)):
        if isinstance(t, DB.WallType) and t.Kind != DB.WallKind.Curtain:
            continue
        righe = []
        for p in t.Parameters:
            d = p.Definition
            bip = getattr(d, u"BuiltInParameter", None)
            if p.StorageType == DB.StorageType.ElementId:
                el = doc.GetElement(p.AsElementId())
                val = RV.chiave_tipo(el) if el is not None else u"-"
            else:
                val = p.AsValueString() or u"%s" % (p.AsInteger() if p.StorageType == DB.StorageType.Integer else p.AsString())
            righe.append(u"%s [%s] = %s" % (d.Name, bip, val))
        out[RV.chiave_tipo(t)] = sorted(righe)
    return out


def aggiorna_comando(uidoc):
    """Il comando Aggiorna facciata vero (comandi.aggiorna) sulle facciate CDV del progetto,
    selezionate per lui; poi annulla e rimette la selezione."""
    from Autodesk.Revit import DB
    from facciate import comandi as CF
    from facciate import revit_facciata as RV
    import avviso_wpf as AVW
    doc = uidoc.Document
    muri = [m for m in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
            if RV.e_facciata(m) and RV.ha_schema(m)]
    detti = []
    originali = (AVW.mostra, AVW.errore, AVW.attenzione)
    AVW.mostra = lambda t, *a, **k: detti.append(u"mostra: %s" % t)
    AVW.errore = lambda t, *a, **k: detti.append(u"errore: %s" % t)
    AVW.attenzione = lambda t, *a, **k: detti.append(u"attenzione: %s" % t)
    prima = uidoc.Selection.GetElementIds()
    gruppo = DB.TransactionGroup(doc, u"CDV prova comando aggiorna")
    gruppo.Start()
    try:
        uidoc.Selection.SetElementIds(RV._lista_id([m.Id for m in muri]))
        CF.aggiorna(uidoc)
    except Exception:
        detti.append(traceback.format_exc())
    finally:
        gruppo.RollBack()
        AVW.mostra, AVW.errore, AVW.attenzione = originali
        uidoc.Selection.SetElementIds(prima)
    return {u"muri": [RV.chiave_id(m.Id) for m in muri], u"avvisi": detti}


def aggiorna_progetto(doc):
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    from facciate import schema as S
    muri = [m for m in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
            if RV.e_facciata(m) and RV.ha_schema(m)]
    out = []
    gruppo = DB.TransactionGroup(doc, u"CDV prova aggiorna")
    gruppo.Start()
    try:
        for m in muri:
            voce = {u"muro": RV.chiave_id(m.Id), u"tipo": RV.nome_el(m.WallType),
                    u"parametri_tipo": _parametri_tipo(doc, m.WallType),
                    u"montanti_prima": len(list(m.CurtainGrid.GetMullionIds())),
                    u"schema_nel_tipo": (RV._schema_di(m.WallType) or {}).get(u"nome"),
                    u"schema_sul_muro": (RV._schema_di(m) or {}).get(u"nome")}
            s = RV.schema_salvato(m)
            if s is None:
                voce[u"errore"] = u"schema salvato non letto"
                out.append(voce)
                continue
            try:
                fac = RV.leggi(doc, m)
                voce.update(lunghezza=round(fac.lunghezza, 1), altezza=round(fac.altezza, 1))
                prima = _linee_trovate(doc, m.CurtainGrid, fac)
                voce[u"esito"] = RV.applica_coppie(doc, [(m, s)], u"CDV prova aggiorna")
                voce[u"differenze"] = _confronta(doc, m, s)
                voce[u"montanti_dopo"] = len(list(m.CurtainGrid.GetMullionIds()))
                voce[u"schema"] = S.descrizione(s)
                voce[u"classi"] = s[u"classi"]
                dopo = _linee_trovate(doc, m.CurtainGrid, fac)
                voce[u"cambiate"] = prima != dopo
                if prima != dopo:
                    voce[u"linee_prima"], voce[u"linee_dopo"] = prima, dopo
            except Exception as ex:
                voce.update(errore=u"%s" % ex, traccia=traceback.format_exc())
            out.append(voce)
    finally:
        gruppo.RollBack()
    return out or u"nessuna facciata CDV nel progetto"


def _linee_trovate(doc, griglia, fac):
    from facciate import revit_facciata as RV
    v, o = [], []
    for ln in RV.linee_esistenti(doc, griglia):
        x, y = fac.coordinate(ln.FullCurve.Evaluate(0.5, True))
        tutti = len(list(ln.AllSegmentCurves))
        tolti = tutti - len(list(ln.ExistingSegmentCurves))
        if RV._verticale(ln.FullCurve):
            v.append((round(x, 1), tolti))
        else:
            o.append((round(y, 1), tolti))
    return {u"verticali": sorted(v), u"orizzontali": sorted(o)}


def _classi_di_prova(doc, schema, muro_tipo):
    """Classi diverse da quella predefinita con tipi diversi, per vedere che cambino davvero."""
    from facciate import revit_facciata as RV
    tipi_p = RV.tipi_pannello(doc)
    tipi_m = RV.tipi_montante(doc)
    pan_predef = RV.pannello_predefinito(doc, muro_tipo)
    altro_p = [k for k, t in sorted(tipi_p.items())
               if t.GetType().Name == u"PanelType" and (pan_predef is None or t.Id != pan_predef.Id)]
    altro_m = sorted(tipi_m)
    for k in schema[u"classi"][u"pannelli"]:
        if k != schema[u"pannello"] and altro_p:
            schema[u"classi"][u"pannelli"][k] = altro_p[0]
    for k in schema[u"classi"][u"montanti"]:
        if k not in (u"montante", u"traverso") and len(altro_m) > 1:
            schema[u"classi"][u"montanti"][k] = altro_m[-1]
    return schema


def _lato_giusto(doc, muro):
    """True se x = 0 sta a sinistra guardando la facciata da fuori a meta' muro: chi guarda va
    verso -n e ha la destra in (-n) x Z, quindi la corda da x = 0 a x = L va verso destra."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    fac = RV.leggi(doc, muro)
    n = muro.Orientation if fac.tipo_curva is None else RV.normale_esterna(muro, fac.curva)
    destra = n.Negate().CrossProduct(DB.XYZ.BasisZ)
    corda = fac.punto(fac.lunghezza - 1, 1) - fac.punto(1, 1)
    # per le curve conta il verso a meta' muro: si guarda il tratto vicino al centro
    if fac.tipo_curva is not None:
        corda = fac.punto(fac.lunghezza / 2 + 50, 1) - fac.punto(fac.lunghezza / 2 - 50, 1)
    return corda.DotProduct(destra) > 0


def _confronta(doc, muro, schema):
    """Differenze fra Revit e ritmo.calcola sul muro."""
    from facciate import revit_facciata as RV
    from facciate import ritmo as R
    fac = RV.leggi(doc, muro)
    ris = R.calcola(schema, fac.lunghezza, fac.altezza, fac.quote_livelli)
    trovate = _linee_trovate(doc, muro.CurtainGrid, fac)
    diff = []
    for chiave, linee, senza in ((u"verticali", ris[u"linee_v"], ris[u"senza_linea"][u"verticali"]),
                                 (u"orizzontali", ris[u"linee_o"], ris[u"senza_linea"][u"orizzontali"])):
        attese = sorted((round(l[u"pos"], 1), len(ris[u"tolti"][chiave].get(l[u"indice"], [])))
                        for l in linee if l[u"indice"] not in senza)
        vere = trovate[chiave]
        if len(attese) != len(vere) or any(abs(a[0] - b[0]) > 1 or a[1] != b[1] for a, b in zip(attese, vere)):
            diff.append({u"linee": chiave, u"attese (pos, segmenti tolti)": attese, u"in Revit": vere})
    tipi_p = RV.tipi_pannello(doc)
    pan_predef = RV.pannello_predefinito(doc, muro.WallType)
    sbagliati = []
    griglia = muro.CurtainGrid
    veri = 0                 # le celle unite lasciano pannelli senza geometria: non contano
    for pid in griglia.GetPanelIds():
        el = doc.GetElement(pid)
        bb = el.get_BoundingBox(None) if el is not None else None
        if bb is None:
            continue
        veri += 1
        x, y = fac.coordinate((bb.Min + bb.Max) * 0.5)
        c = R.trova_cella(ris[u"celle"], ris[u"colonne"], ris[u"righe"], x, y)
        if c is None:
            sbagliati.append(u"pannello fuori a %d, %d" % (x, y))
            continue
        t = RV._tipo_di(schema[u"classi"][u"pannelli"], c[u"classe"], tipi_p, pan_predef)
        if t is not None and el.GetTypeId() != t.Id:
            vero = doc.GetElement(el.GetTypeId())
            sbagliati.append(u"%s a %d, %d: %s invece di %s" % (
                c[u"classe"], x, y, RV.chiave_tipo(vero) if vero else u"?", RV.chiave_tipo(t)))
    if sbagliati:
        diff.append({u"pannelli": sbagliati})
    attese = len(ris[u"celle"])
    if veri != attese:
        diff.append({u"pannelli_contati": veri, u"celle_attese": attese})
    return diff


def curva_di_prova(curva, lunghezza, x0, y0, raggio=8000.0):
    """Linea di ubicazione di un muro di prova lungo lunghezza mm (sviluppo), che parte da
    (x0, y0) in mm: retta, arco di raggio 8 m (o piu' grande, se servirebbe piu' di 3/4 di
    giro) con la pancia verso +Y, o mezza ellisse 9:5 scalata."""
    import math
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    MM = RV.MM
    if curva == RV.ARCO:
        r = max(raggio, lunghezza / (1.5 * math.pi))
        th = lunghezza / r
        c = DB.XYZ((x0 + lunghezza / 2) * MM, (y0 - r * math.cos(th / 2)) * MM, 0)
        return DB.Arc.Create(c, r * MM, math.pi / 2 - th / 2, math.pi / 2 + th / 2, DB.XYZ.BasisX, DB.XYZ.BasisY)
    if curva == RV.ELLISSE:
        a, b = 9.0, 5.0
        meta = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b))) / 2   # Ramanujan
        k = lunghezza / meta
        c = DB.XYZ((x0 + a * k) * MM, y0 * MM, 0)
        return DB.Ellipse.CreateCurve(c, a * k * MM, b * k * MM, DB.XYZ.BasisX, DB.XYZ.BasisY, 0.0, math.pi)
    return DB.Line.CreateBound(DB.XYZ(x0 * MM, y0 * MM, 0), DB.XYZ((x0 + lunghezza) * MM, y0 * MM, 0))


def _allunga(curva, mm):
    """La stessa curva allungata di mm alla fine (retta, arco o ellisse)."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    MM = RV.MM
    if isinstance(curva, DB.Line):
        p0, p1 = curva.GetEndPoint(0), curva.GetEndPoint(1)
        return DB.Line.CreateBound(p0, p1 + (p1 - p0).Normalize() * (mm * MM))
    t0, t1 = curva.GetEndParameter(0), curva.GetEndParameter(1)
    nuova = curva.Clone()
    nuova.MakeUnbound()
    nuova.MakeBound(t0, t1 + (t1 - t0) * mm * MM / curva.Length)
    return nuova


def _accorcia(curva, frazione):
    """La prima frazione della curva."""
    t0, t1 = curva.GetEndParameter(0), curva.GetEndParameter(1)
    nuova = curva.Clone()
    nuova.MakeBound(t0, t0 + (t1 - t0) * frazione)
    return nuova


def _stira_e_aggiorna(doc, muro, messaggi, piu_lungo, piu_alto):
    """Allunga e alza il muro, poi rifa' cio' che fa Aggiorna facciata."""
    from facciate import revit_facciata as RV
    MM = RV.MM
    t = RV.transazione(doc, u"CDV prova: stira", messaggi)
    t.Start()
    muro.Location.Curve = _allunga(muro.Location.Curve, piu_lungo)
    h = RV._param(muro, u"WALL_USER_HEIGHT_PARAM")
    h.Set(h.AsDouble() + piu_alto * MM)
    t.Commit()
    salvato = RV.schema_salvato(muro)
    if salvato is None:
        return {u"errore": u"schema salvato non letto"}, salvato
    return RV.applica_coppie(doc, [(muro, salvato)], u"CDV prova: aggiorna"), salvato


def _stesso_tipo(doc, muro, schema, messaggi):
    """Un secondo muro (piu' corto) del tipo CDV del primo; il ritmo riapplicato al primo deve
    rifare anche lui."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    MM = RV.MM
    t = RV.transazione(doc, u"CDV prova: secondo muro", messaggi)
    t.Start()
    sposta = DB.Transform.CreateTranslation(DB.XYZ(0, -1500 * MM, 0))
    linea = _accorcia(muro.Location.Curve, 0.6).CreateTransformed(sposta)
    altro = DB.Wall.Create(doc, linea, muro.WallType.Id, muro.LevelId, 5000 * MM, 0.0, False, False)
    t.Commit()
    esito = RV.applica(doc, [muro], schema)
    voci = esito[u"muri"]
    seguito = [v for v in voci if v.get(u"stesso_tipo") and v[u"muro"] == RV.chiave_id(altro.Id)]
    return {u"tipo": RV.nome_el(muro.WallType), u"secondo_aggiornato": bool(seguito),
            u"errori": [v[u"errore"] for v in voci if u"errore" in v],
            u"differenze_secondo": _confronta(doc, altro, schema),
            u"schema_nel_tipo": RV._schema_di(muro.WallType) is not None,
            u"schema_sul_muro": RV._schema_di(muro) is not None}


def prova(doc, nomi=None, lunghezza=12000.0, altezza=7000.0, tieni=False, aggiorna=False, curva=None):
    from Autodesk.Revit import DB
    from facciate import catalogo as C
    from facciate import revit_facciata as RV
    from facciate import schema as S
    MM = RV.MM
    tipo = [t for t in DB.FilteredElementCollector(doc).OfClass(DB.WallType) if t.Kind == DB.WallKind.Curtain]
    if not tipo:
        return u"nel progetto non c'è un tipo di facciata continua"
    tipo = sorted(tipo, key=lambda t: RV.nome_el(t))[0]
    out = []
    messaggi = []
    gruppo = DB.TransactionGroup(doc, u"CDV prova facciate")
    gruppo.Start()
    try:
        t = RV.transazione(doc, u"CDV prova: livelli", messaggi)
        t.Start()
        livelli = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
        base = livelli[0]
        if not [l for l in livelli if 1000 * MM < l.ProjectElevation - base.ProjectElevation < altezza * MM]:
            DB.Level.Create(doc, base.Elevation + 3500 * MM)
        t.Commit()
        for n, schema in enumerate(C.preimpostati()):
            if nomi and schema[u"nome"] not in nomi:
                continue
            voce = {u"nome": schema[u"nome"], u"descrizione": S.descrizione(schema)}
            if curva:
                voce[u"curva"] = curva
            try:
                t = RV.transazione(doc, u"CDV prova: muro", messaggi)
                t.Start()
                y = -20000.0 - n * (12000.0 if curva else 3000.0)
                linea = curva_di_prova(curva, lunghezza, 0.0, y)
                muro = DB.Wall.Create(doc, linea, tipo.Id, base.Id, altezza * MM, 0.0, False, False)
                t.Commit()
                schema = _classi_di_prova(doc, schema, tipo)
                esito = RV.applica(doc, [muro], schema)
                voce[u"applica"] = esito
                voce[u"parametri_tipo"] = _parametri_tipo(doc, muro.WallType)
                diff = _confronta(doc, muro, schema)
                voce[u"differenze"] = diff
                salvato = RV.schema_salvato(muro)
                voce[u"schema_salvato"] = salvato == S.normalizza(schema)
                errore = esito[u"muri"][0].get(u"errore")
                lato = _lato_giusto(doc, muro)
                voce[u"lato_giusto"] = lato
                voce[u"esito"] = u"errore" if errore else (
                    u"da controllare" if diff or not voce[u"schema_salvato"] or not lato else u"ok")
                if aggiorna:
                    esito2, salvato = _stira_e_aggiorna(doc, muro, messaggi, 2400.0, 1000.0)
                    voce[u"aggiorna"] = esito2
                    if salvato is not None:
                        diff2 = _confronta(doc, muro, salvato)
                        voce[u"differenze_aggiorna"] = diff2
                        err2 = (esito2.get(u"muri") or [{}])[0].get(u"errore")
                        voce[u"esito_aggiorna"] = u"errore" if err2 else (u"da controllare" if diff2 else u"ok")
                    else:
                        voce[u"esito_aggiorna"] = u"errore"
                    st = _stesso_tipo(doc, muro, schema, messaggi)
                    voce[u"stesso_tipo"] = st
                    voce[u"esito_stesso_tipo"] = u"ok" if (
                        st[u"secondo_aggiornato"] and not st[u"errori"] and not st[u"differenze_secondo"]
                        and st[u"schema_nel_tipo"] and not st[u"schema_sul_muro"]) else u"da controllare"
            except Exception as ex:
                voce.update(esito=u"errore", errore=u"%s" % ex, traccia=traceback.format_exc())
            out.append(voce)
    finally:
        if tieni:
            gruppo.Assimilate()
        else:
            gruppo.RollBack()
    if messaggi:
        out.append({u"avvisi_revit": messaggi})
    return out


def _clic(win, x, y, maiuscolo=False):
    """Clic simulato sul disegno nel punto (x, y) in mm (Maiusc: aggiunge alla scelta)."""
    from facciate import anteprima as AN
    el = AN.elemento_in_punto(win.ris, x, y, 1.0)
    if el is None:
        win.sel = None
    elif el[0] == u"cella":
        if maiuscolo and win.sel and win.sel[u"tipo"] == u"celle":
            win.sel[u"punti"].append((x, y))
        else:
            win.sel = {u"tipo": u"celle", u"punti": [(x, y)]}
    else:
        win.sel = {u"tipo": el[0], u"pos": el[1][u"pos"]}
    win.vai_al_passo(4)


def prova_finestra(nomi=None):
    """Per ogni schema: costruisce la finestra, percorre i passi, cambia modo, aggiunge un
    modulo, assegna classi, unisce e separa celle. [{nome, esito, errore, ...}]"""
    from facciate import catalogo as C
    from facciate import ritmo as R
    from facciate import schema as S
    from facciate import ui as UI
    tipi = {u"pannelli": [u"Pannello di sistema: Vetrato", u"Pannello di sistema: Pieno"],
            u"montanti": [u"Montante rettangolare: 50 x 150 mm"]}
    out = []
    for base in C.preimpostati():
        if nomi and base[u"nome"] not in nomi:
            continue
        voce = {u"nome": base[u"nome"]}
        win = None
        try:
            win = UI.FinestraFacciata(schema=S.copia(base), tipi=tipi)
            for n in (1, 2, 3, 4, 5, 2):
                win.vai_al_passo(n)
            for k in (u"colonne", u"righe"):
                for modo, _e in R.MODI:
                    win.schema[k][u"modo"] = modo
                    win.editor_regola(k)
                    win.ridisegna()
            win.schema = S.copia(base)
            win.carica_schema()
            S.aggiungi_modulo(win.schema[u"colonne"])
            win.editor_regola(u"colonne")
            win.ridisegna()
            win.schema = S.copia(base)
            win.carica_schema()
            col, rig = win.ris[u"colonne"], win.ris[u"righe"]
            x0 = (col[0][u"da"] + col[0][u"a"]) / 2.0
            y0 = (rig[-1][u"da"] + rig[-1][u"a"]) / 2.0
            _clic(win, x0, y0)
            win.assegna(u"prova")
            voce[u"classe_assegnata"] = u"prova" in win.schema[u"classi"][u"pannelli"]
            if len(col) > 1:
                _clic(win, (col[1][u"da"] + col[1][u"a"]) / 2.0, y0, maiuscolo=True)
                win.su_unisci(None, None)
                voce[u"unioni"] = len(win.schema[u"unioni"])
                _clic(win, x0, y0)
                win.su_separa(None, None)
            if win.ris[u"linee_v"]:
                _clic(win, win.ris[u"linee_v"][0][u"pos"], y0)
                win.assegna(u"lesena_prova")
                voce[u"linea_assegnata"] = u"lesena_prova" in win.schema[u"classi"][u"montanti"]
            win.vai_al_passo(5)
            voce[u"righe_tipi"] = win.pnlTipiPannelli.Children.Count + win.pnlTipiMontanti.Children.Count
            win.su_applica(None, None)
            voce[u"risultato"] = win.risultato is not None
            voce[u"errori"] = win.txtErrori.Text
            voce[u"esito"] = u"ok" if win.risultato is not None else u"da controllare"
        except Exception as ex:
            voce.update(esito=u"errore", errore=u"%s" % ex, traccia=traceback.format_exc())
        finally:
            if win is not None:
                try:
                    win.Close()
                except Exception:
                    pass
        out.append(voce)
    return out


def foto_finestra(nome):
    """Immagini PNG dei passi della finestra per guardarla senza cliccare. Ritorna i percorsi."""
    import clr
    clr.AddReference("PresentationCore")
    from System.IO import File
    from System.Windows.Media import PixelFormats
    from System.Windows.Media.Imaging import PngBitmapEncoder, BitmapFrame, RenderTargetBitmap
    from facciate import catalogo as C
    from facciate import schema as S
    from facciate import ui as UI

    base = [s for s in C.preimpostati() if s[u"nome"] == nome][0]
    cartella = os.path.join(tempfile.gettempdir(), u"CDV facciate prova", u"foto")
    if not os.path.isdir(cartella):
        os.makedirs(cartella)
    win = UI.FinestraFacciata(schema=S.copia(base))
    out = []

    def scatta(etichetta):
        win.UpdateLayout()
        win.ridisegna()
        win.UpdateLayout()
        el = win.Content
        bmp = RenderTargetBitmap(int(el.ActualWidth), int(el.ActualHeight), 96, 96, PixelFormats.Pbgra32)
        bmp.Render(el)
        enc = PngBitmapEncoder()
        enc.Frames.Add(BitmapFrame.Create(bmp))
        percorso = os.path.join(cartella, u"%s %s.png" % (nome, etichetta))
        flusso = File.Create(percorso)
        try:
            enc.Save(flusso)
        finally:
            flusso.Close()
        out.append(percorso)

    try:
        win.ShowActivated = False
        win.WindowStartupLocation = 0       # Manual
        win.Left, win.Top = -20000, -20000
        win.Show()
        for n in range(1, 6):
            win.vai_al_passo(n)
            scatta(u"passo %d" % n)
        col, rig = win.ris[u"colonne"], win.ris[u"righe"]
        _clic(win, (col[0][u"da"] + col[0][u"a"]) / 2.0, (rig[0][u"da"] + rig[0][u"a"]) / 2.0)
        scatta(u"cella scelta")
    finally:
        win.Close()
    return out


# --- casi limite (?casi=1) ---------------------------------------------------------------
def casi(doc, solo=None):
    """Muri girati, offset, livelli vicini, ritagli, curve, gruppi, tipi con montanti...:
    per ognuno applica e confronta; poi annulla tutto."""
    from Autodesk.Revit import DB
    from facciate import catalogo as C
    from facciate import revit_facciata as RV
    from facciate import ritmo as R
    from facciate import schema as S
    MM = RV.MM
    preset = dict((s[u"nome"], s) for s in C.preimpostati())
    tipi = sorted(RV.tipi_facciata(doc), key=lambda t: RV.nome_el(t))
    tipo = [t for t in tipi if not RV.nome_el(t).endswith(S.SUFFISSO_TIPO)][0]
    out = []
    messaggi = []
    gruppo = DB.TransactionGroup(doc, u"CDV prova casi")
    gruppo.Start()
    try:
        livelli = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
        base = livelli[0]
        y = [-60000 * MM]

        def muro(p0, p1, altezza=7000.0, t=None, offset=0.0):
            tr = RV.transazione(doc, u"CDV prova: muro", messaggi)
            tr.Start()
            m = DB.Wall.Create(doc, DB.Line.CreateBound(p0, p1), (t or tipo).Id, base.Id,
                               altezza * MM, offset * MM, False, False)
            stato = tr.Commit()
            if stato != DB.TransactionStatus.Committed or not m.IsValidObject:
                raise RuntimeError(u"muro di prova non creato (%s; %s)" % (stato, u"; ".join(messaggi[-3:])))
            return m

        def curvo(tipo_curva=RV.ARCO, lunghezza=12000.0, altezza=7000.0, t=None, girato=False,
                  al_contrario=False, raggio=8000.0):
            y[0] -= 20000 * MM
            c = curva_di_prova(tipo_curva, lunghezza, 0.0, y[0] / MM, raggio)
            if al_contrario:
                c = c.CreateReversed()
            tr = RV.transazione(doc, u"CDV prova: muro curvo", messaggi)
            tr.Start()
            m = DB.Wall.Create(doc, c, (t or tipo).Id, base.Id, altezza * MM, 0.0, False, False)
            if girato:
                m.Flip()
            tr.Commit()
            return m

        def dritto(lunghezza=12000.0, **kw):
            y[0] -= 4000 * MM
            return muro(DB.XYZ(0, y[0], 0), DB.XYZ(lunghezza * MM, y[0], 0), **kw)

        def modifica(fn):
            tr = RV.transazione(doc, u"CDV prova: modifica", messaggi)
            tr.Start()
            r = fn()
            tr.Commit()
            return r

        def esito(nome, muri, schema, atteso_errore=False, extra=None, riga_sola=False):
            voce = {u"caso": nome}
            try:
                e = RV.applica(doc, muri, schema)
                errori = [v[u"errore"] for v in e[u"muri"] if u"errore" in v]
                avvisi = [a for v in e[u"muri"] if u"report" in v for a in v[u"report"][u"avvisi"]]
                if riga_sola:          # voluto: il piano basso diventa una riga sola
                    voce[u"avvisi_voluti"] = [a for a in avvisi if u"una riga sola" in a]
                    avvisi = [a for a in avvisi if u"una riga sola" not in a]
                diff = []
                for m in muri:
                    if m.IsValidObject and not errori:
                        d = _confronta(doc, m, RV.schema_salvato(m) or schema)
                        if d:
                            diff.append({RV.chiave_id(m.Id): d})
                lati = [_lato_giusto(doc, m) for m in muri if m.IsValidObject and not errori]
                if not all(lati):
                    voce[u"problema"] = u"x = 0 non e' a sinistra visto da fuori"
                voce.update(errori=errori, avvisi=avvisi[:5], differenze=diff,
                            tipi=sorted(set(RV.nome_el(m.WallType) for m in muri if m.IsValidObject)))
                if extra is not None:
                    voce.update(extra(muri, e))
                if atteso_errore:
                    voce[u"esito"] = u"ok" if errori else u"da controllare (doveva dare errore)"
                else:
                    voce[u"esito"] = u"ok" if not errori and not diff and not avvisi and not voce.get(u"problema") else u"da controllare"
            except Exception as ex:
                voce.update(esito=u"eccezione", errore=u"%s" % ex, traccia=traceback.format_exc()[-800:])
            out.append(voce)

        def vuoi(nome):
            return not solo or nome in solo

        # 1. disegnato da destra a sinistra, 2. girato, 3. diagonale
        if vuoi(u"da destra"):
            y[0] -= 4000 * MM
            esito(u"da destra", [muro(DB.XYZ(12000 * MM, y[0], 0), DB.XYZ(0, y[0], 0))], preset[u"A A B con lesena"])
        if vuoi(u"girato"):
            m = dritto()
            modifica(lambda: m.Flip())
            esito(u"girato", [m], preset[u"A A B con lesena"])
        if vuoi(u"diagonale"):
            y[0] -= 15000 * MM
            esito(u"diagonale", [muro(DB.XYZ(0, y[0], 0), DB.XYZ(10392 * MM, y[0] + 6000 * MM, 0))],
                  preset[u"Vetro con parapetto"])
        # 4. offset di base e cima legata a un livello
        if vuoi(u"offset e cima"):
            sopra = [l for l in livelli if l.ProjectElevation - base.ProjectElevation > 2000 * MM]
            m = dritto(offset=500.0)
            if sopra:
                def lega():
                    m.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(sopra[0].Id)
                    m.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(200 * MM)
                modifica(lega)
            esito(u"offset e cima", [m], preset[u"Fasce marcapiano"], riga_sola=True,
                  extra=lambda ms, e: {u"altezza_letta": RV.leggi(doc, ms[0]).altezza,
                                       u"altezza_attesa": (sopra[0].ProjectElevation - base.ProjectElevation) / MM + 200 - 500 if sopra else None})
        # 5. livelli vicini (strutturale e finito)
        if vuoi(u"livelli vicini"):
            def due_livelli():
                DB.Level.Create(doc, base.Elevation + 3500 * MM)
                DB.Level.Create(doc, base.Elevation + 3540 * MM)
                DB.Level.Create(doc, base.Elevation + 5000 * MM)
                DB.Level.Create(doc, base.Elevation + 5002 * MM)
            modifica(due_livelli)
            esito(u"livelli vicini", [dritto()], preset[u"Fasce marcapiano"], riga_sola=True,
                  extra=lambda ms, e: {u"righe": [round(t[u"a"] - t[u"da"]) for t in R.righe(
                      7000, preset[u"Fasce marcapiano"][u"righe"], RV.leggi(doc, ms[0]).quote_livelli)]})
        # 6. ritaglio di pochi mm con misura fissa
        if vuoi(u"ritaglio piccolo"):
            s = S.nuovo(S.regola([S.modulo(u"A", 1500)], [u"A"], R.FISSO),
                        S.regola([S.modulo(u"A", 1000)], [u"A"], R.FISSO), nome=u"Prova ritaglio")
            esito(u"ritaglio piccolo", [dritto(12003.0, altezza=7002.0)], s,
                  extra=lambda ms, e: {u"colonne": [round(t[u"a"] - t[u"da"], 1) for t in R.posizioni(12003, s[u"colonne"])]})
        # 7. facciate curve
        if vuoi(u"curvo"):
            def arco():
                y[0] -= 20000 * MM
                c = DB.Arc.Create(DB.XYZ(0, y[0], 0), DB.XYZ(10000 * MM, y[0], 0), DB.XYZ(5000 * MM, y[0] + 2000 * MM, 0))
                return DB.Wall.Create(doc, c, tipo.Id, base.Id, 7000 * MM, 0.0, False, False)
            esito(u"curvo", [modifica(arco)], preset[u"Modulo costante"])
        if vuoi(u"arco"):
            def sviluppo(ms, e):
                # misure fra le linee verticali come angolo x raggio (senza le funzioni del tool)
                import math
                m = ms[0]
                c = m.Location.Curve
                centro, r = c.Center, c.Radius
                a0 = math.atan2((c.GetEndPoint(0) - centro).Y, (c.GetEndPoint(0) - centro).X)
                pos = []
                for ln in RV.linee_esistenti(doc, m.CurtainGrid):
                    if RV._verticale(ln.FullCurve):
                        q = ln.FullCurve.GetEndPoint(0) - centro
                        da = (math.atan2(q.Y, q.X) - a0) % (2 * math.pi)
                        pos.append(da * r / MM)
                pos.sort()
                fac = RV.leggi(doc, m)
                ris = R.calcola(preset[u"A A B con lesena"], fac.lunghezza, fac.altezza, fac.quote_livelli)
                attese = sorted(l[u"pos"] if not fac.da_fine else fac.lunghezza - l[u"pos"] for l in ris[u"linee_v"])
                scarti = [round(abs(x - y), 2) for x, y in zip(pos, attese)]
                return {u"linee_misurate": [round(x) for x in pos], u"scarto_max_mm": max(scarti) if scarti else None,
                        u"problema": len(pos) != len(attese) or (scarti and max(scarti) > 1.0)}
            esito(u"arco", [curvo()], preset[u"A A B con lesena"], extra=sviluppo)
        if vuoi(u"arco girato"):
            esito(u"arco girato", [curvo(girato=True)], preset[u"A A B con lesena"])
        if vuoi(u"arco al contrario"):
            esito(u"arco al contrario", [curvo(al_contrario=True)], preset[u"A A B con lesena"])
        if vuoi(u"arco al contrario girato"):
            esito(u"arco al contrario girato", [curvo(al_contrario=True, girato=True)], preset[u"A-B alternato"])
        if vuoi(u"arco stretto"):
            esito(u"arco stretto", [curvo(lunghezza=11000.0, raggio=3000.0)], preset[u"Modulo costante"],
                  extra=lambda ms, e: {u"raggio": round(ms[0].Location.Curve.Radius / MM)})
        if vuoi(u"arco con livelli"):
            esito(u"arco con livelli", [curvo()], preset[u"Fasce marcapiano"], riga_sola=True)
        if vuoi(u"arco con celle unite"):
            esito(u"arco con celle unite", [curvo()], preset[u"Parapetto continuo"], riga_sola=True)
        if vuoi(u"ellisse"):
            esito(u"ellisse", [curvo(RV.ELLISSE)], preset[u"A-B alternato"])
        if vuoi(u"ellisse girata"):
            esito(u"ellisse girata", [curvo(RV.ELLISSE, girato=True)], preset[u"Vetro con parapetto"], riga_sola=True)
        if vuoi(u"arco stirato"):
            m = curvo()
            RV.applica(doc, [m], preset[u"A A B con lesena"])

            def stira(ms, e):
                e2, salvato = _stira_e_aggiorna(doc, ms[0], messaggi, 2400.0, 1000.0)
                err = [v[u"errore"] for v in e2.get(u"muri", []) if u"errore" in v]
                d = _confronta(doc, ms[0], salvato) if salvato else [u"schema non letto"]
                return {u"dopo_stirato": {u"errori": err, u"differenze": d},
                        u"problema": bool(err or d)}
            esito(u"arco stirato", [m], preset[u"A A B con lesena"], extra=stira)
        if vuoi(u"arco stesso tipo"):
            m = curvo()
            s = S.copia(preset[u"A-B alternato"])
            RV.applica(doc, [m], s)

            def secondo(ms, e):
                st = _stesso_tipo(doc, ms[0], s, messaggi)
                return {u"stesso_tipo": st, u"problema": not st[u"secondo_aggiornato"] or bool(
                    st[u"errori"] or st[u"differenze_secondo"])}
            esito(u"arco stesso tipo", [m], s, extra=secondo)
        # 8. muro corto e basso
        if vuoi(u"corto"):
            esito(u"corto", [dritto(400.0, altezza=500.0)], preset[u"Modulo costante"])
        # 9. tipo con montanti interni (e classe senza montante)
        if vuoi(u"montanti del tipo"):
            mt = sorted(RV.tipi_montante(doc).items())
            if not mt:
                out.append({u"caso": u"montanti del tipo", u"esito": u"saltato: nessun tipo di montante"})
            else:
                def tipo_montanti():
                    t = tipo.Duplicate(u"Prova montanti %d" % len(out))
                    for n in RV._MONTANTI_INTERNI:
                        RV._param(t, n).Set(mt[0][1].Id)
                    return t
                tm = modifica(tipo_montanti)
                out.append({u"caso": u"tipo con montanti", u"esito": u"info", u"montante": mt[0][0],
                            u"valido": tm.IsValidObject})
                s = S.copia(preset[u"Modulo costante"])
                s[u"nome"] = u""
                def attesi_su(m, verticali=True):
                    r = R.calcola(s, 12000, 7000, RV.leggi(doc, m).quote_livelli)
                    n = len(r[u"linee_o"]) * len(r[u"colonne"])
                    return n + (len(r[u"linee_v"]) * len(r[u"righe"]) if verticali else 0)

                def conta(ms, e):
                    rep = e[u"muri"][0].get(u"report") or {}
                    n = sum(rep.get(u"montanti", {}).values())
                    attesi = attesi_su(ms[0])
                    return {u"montanti": n, u"attesi": attesi, u"problema": n != attesi}
                esito(u"montanti del tipo", [dritto(t=tm)], s, extra=conta)
                s2 = S.copia(s)
                s2[u"nome"] = u"Senza montanti verticali"
                s2[u"classi"][u"montanti"][R.MONTANTE] = S.NESSUNO
                def conta2(ms, e):
                    rep = e[u"muri"][0].get(u"report") or {}
                    n = sum(rep.get(u"montanti", {}).values())
                    attesi = attesi_su(ms[0], verticali=False)
                    return {u"montanti": n, u"attesi": attesi, u"problema": n != attesi}
                esito(u"montanti nessuno", [dritto(t=tm)], s2, extra=conta2)
        # 10. due facciate di tipi diversi, schema senza nome
        if vuoi(u"due tipi"):
            altri = [t for t in tipi if t.Id != tipo.Id and not RV.nome_el(t).endswith(S.SUFFISSO_TIPO)]
            if altri:
                s = S.copia(preset[u"A-B alternato"])
                s[u"nome"] = u""
                esito(u"due tipi", [dritto(), dritto(t=altri[0])], s,
                      extra=lambda ms, e: {u"problema": len(set(RV.nome_el(m.WallType) for m in ms)) != 2})
        # 11. nome con caratteri che Revit non vuole
        if vuoi(u"nome strano"):
            s = S.copia(preset[u"Modulo costante"])
            s[u"nome"] = u"Piano [1]: nord; {prova}?"
            esito(u"nome strano", [dritto()], s)
        # 12. muro in un gruppo
        if vuoi(u"gruppo"):
            m = dritto()
            modifica(lambda: doc.Create.NewGroup(RV._lista_id([m.Id])))
            esito(u"gruppo", [m], preset[u"Modulo costante"])
        # 13. ritmo nuovo su un tipo CDV gia' usato da un'altra facciata: quella non cambia
        if vuoi(u"cambio nome"):
            a, b = dritto(), dritto()
            RV.applica(doc, [a, b], preset[u"Modulo costante"])
            s = S.copia(preset[u"A-B alternato"])

            def solo_a(ms, e):
                return {u"b_tipo": RV.nome_el(b.WallType), u"b_ok": not _confronta(doc, b, preset[u"Modulo costante"]),
                        u"problema": RV.nome_el(b.WallType) != u"Modulo costante CDV" or bool(_confronta(doc, b, preset[u"Modulo costante"]))}
            esito(u"cambio nome", [a], s, extra=solo_a)
        # 16. facciata fatta prima: ritmo sul muro, tipo CDV senza ritmo; Aggiorna lo sposta nel tipo
        if vuoi(u"ritmo vecchio"):
            m = dritto()
            vecchio = S.copia(preset[u"Fasce marcapiano"])

            def come_prima():
                t = RV.tipo_cdv(doc, m, {u"nome": u""})
                m.WallType = t
                RV.salva_schema(m, vecchio)
                errore = None
                try:
                    m.DeleteEntity(DB.ExtensibleStorage.Schema.Lookup(Guid(RV.GUID_SCHEMA)))
                    rimasto = RV._schema_di(m) is not None
                except Exception as ex:
                    errore, rimasto = u"%s" % ex, None
                RV.salva_schema(m, vecchio)
                return errore, rimasto
            from System import Guid
            prova_delete = modifica(come_prima)
            letto = RV.schema_salvato(m)
            e = RV.applica_coppie(doc, [(m, letto)], u"CDV prova: aggiorna vecchio")
            voce = {u"caso": u"ritmo vecchio", u"delete_diretto": prova_delete,
                    u"letto": letto is not None, u"tipo": RV.nome_el(m.WallType),
                    u"nel_tipo": RV._schema_di(m.WallType) is not None,
                    u"sul_muro": RV._schema_di(m) is not None,
                    u"errori": [v[u"errore"] for v in e[u"muri"] if u"errore" in v]}
            voce[u"esito"] = u"ok" if (voce[u"letto"] and voce[u"nel_tipo"] and not voce[u"sul_muro"]
                                       and not voce[u"errori"]) else u"da controllare"
            out.append(voce)
        # 17. tipo CDV duplicato in Revit ("Ingresso CDV 2"): Ritmo lo lascia in quel tipo
        if vuoi(u"tipo duplicato"):
            a, b = dritto(), dritto()
            primo = S.copia(preset[u"Modulo costante"])
            primo[u"nome"] = u"Ingresso"
            RV.applica(doc, [a, b], primo)

            def duplica():
                t = a.WallType.Duplicate(u"Ingresso CDV 2")
                b.WallType = t
                return t
            t2 = modifica(duplica)
            copiato = RV.ha_ritmo_nel_tipo(t2)
            # come fa comandi.ritmo
            s2 = RV.schema_salvato(b) or S.copia(primo)
            s2[u"nome"] = S.nome_da_tipo(RV.nome_el(b.WallType), copiato) or s2.get(u"nome") or u""
            s2[u"colonne"][u"moduli"][0][u"misura"] = 900.0

            def controlla(ms, e):
                return {u"ritmo_copiato_da_revit": copiato, u"b_tipo": RV.nome_el(b.WallType),
                        u"a_tipo": RV.nome_el(a.WallType), u"a_invariato": not _confronta(doc, a, primo),
                        u"problema": RV.nome_el(b.WallType) != u"Ingresso CDV 2" or bool(_confronta(doc, a, primo))}
            esito(u"tipo duplicato", [b], s2, extra=controlla)
        # 15. montante angolare scelto per una classe
        if vuoi(u"classe angolare"):
            ang = sorted(k for k, t in RV.tipi_montante(doc).items() if RV._angolare(t))
            out.append({u"caso": u"classe angolare", u"esito": u"da controllare" if ang else u"ok",
                        u"angolari_in_elenco": ang})
        # 14. tutte le classi con tipi diversi e una porta in una cella
        if vuoi(u"porta in una cella"):
            porte = [k for k, t in RV.tipi_pannello(doc).items() if t.Category is not None
                     and RV.chiave_id(t.Category.Id) == int(DB.BuiltInCategory.OST_Doors)]
            s = S.copia(preset[u"A A B con lesena"])
            if porte:
                s[u"classi"][u"pannelli"][u"cieco"] = sorted(porte)[0]
            esito(u"porta in una cella", [dritto()], s, extra=lambda ms, e: {u"porta": sorted(porte)[0] if porte else None})
    finally:
        gruppo.RollBack()
    if messaggi:
        out.append({u"avvisi_revit": messaggi})
    return out


# --- da che parte e' fuori (?orientamento=1) -------------------------------------------
def orientamento(doc):
    """Per muri di base dritti e ad arco (nei due versi, girati e no): la normale della faccia
    esterna vera a meta' muro, wall.Orientation e Z x tangente a meta'. Poi annulla."""
    from Autodesk.Revit import DB
    from facciate import revit_facciata as RV
    MM = RV.MM
    base = [t for t in DB.FilteredElementCollector(doc).OfClass(DB.WallType) if t.Kind == DB.WallKind.Basic][0]
    livello = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)[0]
    y = -150000 * MM
    curve = [
        (u"retta verso +X", DB.Line.CreateBound(DB.XYZ(0, y, 0), DB.XYZ(10000 * MM, y, 0))),
        (u"retta verso -X", DB.Line.CreateBound(DB.XYZ(10000 * MM, y - 5000 * MM, 0), DB.XYZ(0, y - 5000 * MM, 0))),
        (u"arco antiorario (pancia in alto)", DB.Arc.Create(DB.XYZ(10000 * MM, y - 15000 * MM, 0), DB.XYZ(0, y - 15000 * MM, 0),
                                                           DB.XYZ(5000 * MM, y - 12000 * MM, 0))),
        (u"arco orario (pancia in alto)", DB.Arc.Create(DB.XYZ(0, y - 25000 * MM, 0), DB.XYZ(10000 * MM, y - 25000 * MM, 0),
                                                       DB.XYZ(5000 * MM, y - 22000 * MM, 0))),
    ]
    out = []
    t = DB.Transaction(doc, u"CDV prova orientamento")
    t.Start()
    try:
        for nome, c in curve:
            for girato in (False, True):
                m = DB.Wall.Create(doc, c, base.Id, livello.Id, 3000 * MM, 0.0, False, False)
                if girato:
                    m.Flip()
                doc.Regenerate()
                cc = m.Location.Curve
                der = cc.ComputeDerivatives(0.5, True)
                tang = der.BasisX.Normalize()
                zxt = DB.XYZ.BasisZ.CrossProduct(tang)
                n_vera = None
                try:
                    rif = list(DB.HostObjectUtils.GetSideFaces(m, DB.ShellLayerType.Exterior))[0]
                    faccia = m.GetGeometryObjectFromReference(rif)
                    mid = der.Origin + DB.XYZ(0, 0, 1500 * MM)
                    pr = faccia.Project(mid)
                    n_vera = faccia.ComputeNormal(pr.UVPoint) if pr is not None else None
                except Exception as ex:
                    n_vera = u"%s" % ex

                def v(p):
                    return None if p is None or not hasattr(p, u"X") else [round(p.X, 3), round(p.Y, 3)]
                o = m.Orientation
                out.append({u"muro": nome, u"girato": girato, u"Flipped": m.Flipped,
                            u"faccia_esterna": v(n_vera) if hasattr(n_vera, u"X") else n_vera,
                            u"Orientation": v(o), u"Z_x_tangente": v(zxt),
                            u"Orientation_uguale_vera": (o.DotProduct(n_vera) > 0.9) if hasattr(n_vera, u"X") else None,
                            u"ZxT_uguale_vera": (zxt.DotProduct(n_vera) > 0.9) if hasattr(n_vera, u"X") else None,
                            u"ZxT_opposta_vera": (zxt.DotProduct(n_vera) < -0.9) if hasattr(n_vera, u"X") else None})
    finally:
        t.RollBack()
    return out
