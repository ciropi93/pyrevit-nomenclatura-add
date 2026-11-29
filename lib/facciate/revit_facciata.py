# -*- coding: utf-8 -*-
"""Applica uno schema di facciata a curtain wall dritte o curve (unico modulo con le API Revit).

Per ogni muro:
1. tipo "<nome dello schema> CDV" (schema.nome_tipo): copia del tipo di facciata con le
   griglie del tipo spente (layout Nessuno), cosi' restano solo le linee messe dal ritmo; bordi
   e pannello predefinito restano quelli del tipo;
2. tolte le linee griglia di prima, si aggiungono quelle calcolate da ritmo.calcola;
3. celle unite: si tolgono i segmenti interni;
4. montanti su ogni segmento, col tipo della classe della linea;
5. pannelli: ognuno prende il tipo della classe della sua cella;
6. lo schema si salva nel tipo (ExtensibleStorage): tutte le facciate del tipo hanno lo stesso
   ritmo, e applicandolo si aggiornano anche quelle non selezionate (applica_coppie).
   Le facciate fatte prima lo avevano sul muro: si legge ancora (schema_salvato).

Coordinate dello schema: x da sinistra guardando la facciata da fuori, y dal basso del muro;
in mm. Sulle facciate curve (arco, ellisse) x si misura lungo la linea di ubicazione
(prospetto sviluppato) e "fuori" e' quello a meta' muro.
"""
from __future__ import division

from System import Guid
from Autodesk.Revit import DB

from facciate import percorso as P
from facciate import ritmo as R
from facciate import schema as S

MM = 1.0 / 304.8
TOLL_MM = 1.0
NESSUNO = S.NESSUNO              # tipo di una classe di montanti: niente montante su quelle linee

GUID_SCHEMA = u"c2b1d45a-492d-469a-a1cb-317aefbbe9fd"
NOME_SCHEMA = u"CDVFacciataContinua"
CAMPO = u"SchemaJson"
SUFFISSO_TIPO = S.SUFFISSO_TIPO

# parametri del tipo di facciata
_LAYOUT = (u"SPACING_LAYOUT_VERT", u"SPACING_LAYOUT_HORIZ")
# montanti interni predefiniti: (linee verticali, linee orizzontali); in Revit 2026 sono
# VERT/HORIZ (visto con la prova, "?parametri=1"); GRID2/GRID1 per le versioni vecchie
_MONTANTI_INTERNI = (u"AUTO_MULLION_INTERIOR_VERT", u"AUTO_MULLION_INTERIOR_HORIZ")
_MONTANTI_VECCHI = (u"AUTO_MULLION_INTERIOR_GRID2", u"AUTO_MULLION_INTERIOR_GRID1")


class FacciataErrore(Exception):
    pass


# --- aiuti ----------------------------------------------------------------------------
def nome_el(e):
    return DB.Element.Name.__get__(e)


def chiave_id(eid):
    v = getattr(eid, u"Value", None)          # Revit 2024+
    return v if v is not None else eid.IntegerValue


def chiave_tipo(t):
    """"Famiglia: Tipo", per riconoscere un tipo anche se due famiglie hanno tipi omonimi."""
    try:
        fam = t.FamilyName
    except Exception:
        fam = u""
    return u"%s: %s" % (fam, nome_el(t)) if fam else nome_el(t)


def _msg(ex):
    """Testo di un'eccezione di Revit (alcune non ne hanno)."""
    testo = (u"%s" % ex).strip()
    return testo or u"Revit non lo accetta"


def _bip(nome):
    return getattr(DB.BuiltInParameter, nome, None)


def _param(el, nome):
    b = _bip(nome)
    return el.get_Parameter(b) if b is not None else None


def e_facciata(el):
    return isinstance(el, DB.Wall) and el.WallType is not None and el.WallType.Kind == DB.WallKind.Curtain


def facciate_selezionate(uidoc):
    doc = uidoc.Document
    return [e for e in (doc.GetElement(i) for i in uidoc.Selection.GetElementIds()) if e_facciata(e)]


class _Avvisi(DB.IFailuresPreprocessor):
    """Toglie gli avvisi di Revit (montanti sovrapposti...) e se li segna."""

    def __init__(self, messaggi):
        self.messaggi = messaggi

    def PreprocessFailures(self, accessor):
        for f in accessor.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                try:
                    testo = f.GetDescriptionText()
                except Exception:
                    testo = u"avviso di Revit"
                if testo not in self.messaggi:
                    self.messaggi.append(testo)
                accessor.DeleteWarning(f)
        return DB.FailureProcessingResult.Continue


def transazione(doc, nome, messaggi):
    t = DB.Transaction(doc, nome)
    opz = t.GetFailureHandlingOptions()
    opz.SetFailuresPreprocessor(_Avvisi(messaggi))
    t.SetFailureHandlingOptions(opz)
    return t


# --- geometria del muro -------------------------------------------------------------
ARCO = u"arco"
ELLISSE = u"ellisse"
CAMPIONI_ELLISSE = 256


def normale_esterna(muro, curva, t=0.5):
    """La normale verso fuori del muro nel punto di parametro normalizzato t: Z x tangente,
    al contrario se il muro e' girato (visto in Revit con la faccia esterna dei muri di base,
    prova_revit "?orientamento=1"; sugli archi wall.Orientation e' quella all'inizio)."""
    tang = curva.ComputeDerivatives(t, True).BasisX
    n = DB.XYZ.BasisZ.CrossProduct(DB.XYZ(tang.X, tang.Y, 0).Normalize())
    return n.Negate() if muro.Flipped else n


class Facciata(object):
    """Il muro visto come rettangolo (sviluppato, se curvo): lunghezza, altezza, livelli e
    passaggio mm <-> XYZ."""

    def __init__(self, doc, muro):
        if not e_facciata(muro):
            raise FacciataErrore(u"Non è una facciata continua.")
        curva = muro.Location.Curve if isinstance(muro.Location, DB.LocationCurve) else None
        if isinstance(curva, DB.Line):
            self.tipo_curva = None
        elif isinstance(curva, DB.Arc):
            self.tipo_curva = ARCO
        elif isinstance(curva, DB.Ellipse):
            self.tipo_curva = ELLISSE
        else:
            raise FacciataErrore(u"Facciata su una curva non gestita: solo dritte, ad arco o ellittiche.")
        self.muro = muro
        self.curva = curva
        self.p0 = curva.GetEndPoint(0)
        self.lunghezza = curva.Length / MM
        self.percorso = None
        if self.tipo_curva == ELLISSE:       # il parametro dell'ellisse non va con la lunghezza
            def xy(t):
                q = curva.Evaluate(t, True)
                return q.X / MM, q.Y / MM
            self.percorso = P.Percorso(P.campiona(xy, CAMPIONI_ELLISSE))
            self.lunghezza = self.percorso.lunghezza
        if self.tipo_curva is None:
            d = curva.GetEndPoint(1) - self.p0
            self.d = DB.XYZ(d.X, d.Y, 0).Normalize()
            fuori = muro.Orientation
        else:
            t = curva.ComputeDerivatives(0.5, True).BasisX
            self.d = DB.XYZ(t.X, t.Y, 0).Normalize()       # tangente a meta' muro
            fuori = normale_esterna(muro, curva)
        # da fuori la destra e' Z x n: se il muro va verso destra, x parte dall'inizio
        destra = DB.XYZ.BasisZ.CrossProduct(fuori)
        self.da_fine = self.d.DotProduct(destra) < 0
        livello = doc.GetElement(muro.LevelId)
        base = _param(muro, u"WALL_BASE_OFFSET")
        self.z0 = livello.ProjectElevation + (base.AsDouble() if base is not None else 0.0)
        h = _param(muro, u"WALL_USER_HEIGHT_PARAM")
        self.altezza = h.AsDouble() / MM if h is not None else 0.0
        if self.altezza <= R.TOLLERANZA:
            bb = muro.get_BoundingBox(None)
            self.altezza = (bb.Max.Z - self.z0) / MM if bb is not None else 0.0
        if self.lunghezza <= R.TOLLERANZA or self.altezza <= R.TOLLERANZA:
            raise FacciataErrore(u"Facciata senza lunghezza o altezza.")
        self.quote_livelli = sorted((lv.ProjectElevation - self.z0) / MM
                                    for lv in DB.FilteredElementCollector(doc).OfClass(DB.Level))

    # s: mm lungo la curva dal suo inizio; t: parametro normalizzato della curva
    def _t(self, s):
        if self.percorso is not None:
            return self.percorso.parametro(s)
        return min(1.0, max(0.0, s / self.lunghezza))

    def _s(self, t):
        if self.percorso is not None:
            return self.percorso.ascissa(t)
        return t * self.lunghezza

    def punto(self, x, y):
        s = self.lunghezza - x if self.da_fine else x
        if self.tipo_curva is None:
            return DB.XYZ(self.p0.X + self.d.X * s * MM, self.p0.Y + self.d.Y * s * MM, self.z0 + y * MM)
        q = self.curva.Evaluate(self._t(s), True)
        return DB.XYZ(q.X, q.Y, self.z0 + y * MM)

    def coordinate(self, p):
        if self.tipo_curva is None:
            s = ((p.X - self.p0.X) * self.d.X + (p.Y - self.p0.Y) * self.d.Y) / MM
        else:
            ris = self.curva.Project(DB.XYZ(p.X, p.Y, self.p0.Z))
            s = self._s(self.curva.ComputeNormalizedParameter(ris.Parameter)) if ris is not None else 0.0
        return (self.lunghezza - s if self.da_fine else s), (p.Z - self.z0) / MM


def leggi(doc, muro):
    return Facciata(doc, muro)


# --- tipi disponibili -----------------------------------------------------------------
def _ordina(tipi):
    out = {}
    for t in tipi:
        out.setdefault(chiave_tipo(t), t)
    return out


def _angolare(t):
    p = _param(t, u"MULLION_CORNER_TYPE")
    return p is not None and p.AsInteger() == 1


def tipi_montante(doc):
    """{"Famiglia: Tipo": MullionType} dei montanti che vanno sulle linee interne (gli
    angolari Revit li rifiuta: restano solo per i bordi del tipo)."""
    return _ordina(t for t in DB.FilteredElementCollector(doc).OfClass(DB.MullionType) if not _angolare(t))


def _da_facciata(simbolo):
    """Porte e finestre: solo quelle fatte per stare in una cella (le altre Revit le rifiuta)."""
    try:
        return simbolo.Family.FamilyPlacementType == DB.FamilyPlacementType.CurtainWallPanel
    except Exception:
        return False


def tipi_pannello(doc):
    """{"Famiglia: Tipo": tipo} di cio' che puo' stare in una cella: pannelli di sistema,
    famiglie di pannelli, muri di base, porte e finestre da facciata continua."""
    tipi = list(DB.FilteredElementCollector(doc).OfClass(DB.PanelType))
    tipi += list(DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                 .OfCategory(DB.BuiltInCategory.OST_CurtainWallPanels))
    for cat in (DB.BuiltInCategory.OST_Doors, DB.BuiltInCategory.OST_Windows):
        tipi += [t for t in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(cat)
                 if _da_facciata(t)]
    tipi += [w for w in DB.FilteredElementCollector(doc).OfClass(DB.WallType)
             if w.Kind == DB.WallKind.Basic]
    return _ordina(tipi)


# --- schema salvato sul muro ------------------------------------------------------------
def _storage():
    guid = Guid(GUID_SCHEMA)
    s = DB.ExtensibleStorage.Schema.Lookup(guid)
    if s is not None:
        return s
    sb = DB.ExtensibleStorage.SchemaBuilder(guid)
    sb.SetSchemaName(NOME_SCHEMA)
    sb.SetReadAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
    sb.SetWriteAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
    sb.AddSimpleField(CAMPO, str)
    return sb.Finish()


def salva_schema(el, schema):
    """Scrive lo schema sull'elemento (il tipo CDV; i muri di prima lo avevano su di se')."""
    ent = DB.ExtensibleStorage.Entity(_storage())
    ent.Set(CAMPO, S.to_json(schema))
    el.SetEntity(ent)


def _togli_schema(el):
    s = DB.ExtensibleStorage.Schema.Lookup(Guid(GUID_SCHEMA))
    if s is None:
        return
    try:
        ent = el.GetEntity(s)
        if ent is not None and ent.IsValid():
            el.DeleteEntity(s)
    except Exception:
        pass


def _schema_di(el):
    s = DB.ExtensibleStorage.Schema.Lookup(Guid(GUID_SCHEMA))
    if s is None or el is None:
        return None
    try:
        ent = el.GetEntity(s)
        if ent is None or not ent.IsValid():
            return None
        testo = ent.Get[str](CAMPO)
        return S.from_json(testo) if testo else None
    except Exception:
        return None


def ha_ritmo_nel_tipo(tipo):
    return _schema_di(tipo) is not None


def schema_salvato(muro):
    """Lo schema del muro: quello del suo tipo CDV, se no quello scritto sul muro (facciate
    fatte prima che il ritmo stesse nel tipo), o None."""
    return _schema_di(muro.WallType) or _schema_di(muro)


# --- tipo CDV ----------------------------------------------------------------------------
def tipi_facciata(doc):
    return [t for t in DB.FilteredElementCollector(doc).OfClass(DB.WallType) if t.Kind == DB.WallKind.Curtain]


def muri_per_tipo(doc):
    """{nome del tipo: quante facciate continue del progetto sono di quel tipo}."""
    out = {}
    for m in DB.FilteredElementCollector(doc).OfClass(DB.Wall).WhereElementIsNotElementType():
        if e_facciata(m):
            n = nome_el(m.WallType)
            out[n] = out.get(n, 0) + 1
    return out


def tipo_cdv(doc, muro, schema=None, tieni=False):
    """Il tipo CDV del muro per lo schema (schema.nome_tipo; creato copiando il tipo del muro
    se manca), con le griglie del tipo spente."""
    base = muro.WallType
    nome = S.nome_tipo((schema or {}).get(u"nome"), nome_el(base), tieni, _schema_di(base) is not None)
    if nome == nome_el(base):
        tipo = base
    else:
        esistente = [t for t in tipi_facciata(doc) if nome_el(t) == nome]
        tipo = esistente[0] if esistente else base.Duplicate(nome)
    for n in _LAYOUT:
        p = _param(tipo, n)
        if p is not None and not p.IsReadOnly and p.AsInteger() != 0:
            p.Set(0)                         # layout Nessuno
    return tipo


def montante_predefinito(doc, tipo, verticale):
    """Il montante interno del tipo di facciata per quella direzione (o l'altro, se manca)."""
    i = 0 if verticale else 1
    nomi = (_MONTANTI_INTERNI[i], _MONTANTI_VECCHI[i], _MONTANTI_INTERNI[1 - i], _MONTANTI_VECCHI[1 - i])
    for n in nomi:
        p = _param(tipo, n)
        if p is not None and p.AsElementId() != DB.ElementId.InvalidElementId:
            t = doc.GetElement(p.AsElementId())
            if isinstance(t, DB.MullionType):
                return t
    return None


def pannello_predefinito(doc, tipo):
    p = _param(tipo, u"AUTO_PANEL_WALL")
    return doc.GetElement(p.AsElementId()) if p is not None else None


# --- linee -------------------------------------------------------------------------------
def _verticale(curva):
    d = curva.GetEndPoint(1) - curva.GetEndPoint(0)
    return abs(d.Z) > abs(DB.XYZ(d.X, d.Y, 0).GetLength())


def linee_esistenti(doc, griglia):
    return [doc.GetElement(i) for i in list(griglia.GetUGridLineIds()) + list(griglia.GetVGridLineIds())]


class _Linee(object):
    """Aggiunge le linee: quale fra U e V sia verticale lo si vede dalla prima linea creata."""

    def __init__(self, doc, griglia):
        self.doc = doc
        self.griglia = griglia
        self.u_orizzontale = True
        self.confermato = False      # una linea e' gia' venuta nel verso giusto

    def aggiungi(self, punto, verticale):
        errore = None
        for _giro in (0, 1):
            u = (not self.u_orizzontale) if verticale else self.u_orizzontale
            try:
                linea = self.griglia.AddGridLine(u, punto, False)
            except Exception as ex:
                linea, errore = None, ex
            if linea is not None and _verticale(linea.FullCurve) == verticale:
                self.confermato = True
                return linea
            if linea is not None:
                self.doc.Delete(linea.Id)
            if self.confermato:
                break
            self.u_orizzontale = not self.u_orizzontale
        raise FacciataErrore(u"%s" % (errore or u"verso della linea sbagliato"))


def _sblocca(el):
    try:
        if el.Pinned:
            el.Pinned = False
    except Exception:
        pass
    try:
        if getattr(el, u"Lockable", False) and el.Lock:
            el.Lock = False
    except Exception:
        pass


def _indice(tratti, v):
    for i, t in enumerate(tratti):
        if t[u"da"] - R.TOLLERANZA <= v <= t[u"a"] + R.TOLLERANZA:
            return i
    return None


def _tipo_di(classi, classe, tipi, predefinito):
    """Tipo di Revit di una classe: quello scelto, None per NESSUNO, se no il predefinito."""
    scelto = (classi or {}).get(classe) or u""
    if scelto == NESSUNO:
        return None
    return tipi.get(scelto) or predefinito


# --- applicazione ---------------------------------------------------------------------
def applica_a_muro(doc, muro, schema, tipi_m=None, tipi_p=None, tieni_tipo=False):
    """Applica lo schema al muro (dentro una transazione aperta); tieni_tipo=True (Aggiorna
    facciata) lascia il muro nel suo tipo CDV. Ritorna il report:
    {"tipo", "linee_v", "linee_o", "segmenti_tolti", "montanti", "pannelli", "avvisi"}."""
    tipi_m = tipi_m if tipi_m is not None else tipi_montante(doc)
    tipi_p = tipi_p if tipi_p is not None else tipi_pannello(doc)
    fac = Facciata(doc, muro)
    ris = R.calcola(schema, fac.lunghezza, fac.altezza, fac.quote_livelli)
    avvisi = list(ris.get(u"avvisi") or [])

    # 1. tipo CDV
    tipo = tipo_cdv(doc, muro, schema, tieni_tipo)
    if muro.WallType.Id != tipo.Id:
        muro.WallType = tipo
    doc.Regenerate()

    # 2. via le linee di prima, dentro quelle nuove
    griglia = muro.CurtainGrid
    vecchie = linee_esistenti(doc, griglia)
    for ln in vecchie:
        _sblocca(ln)
    if vecchie:
        doc.Delete(_lista_id([ln.Id for ln in vecchie]))
    doc.Regenerate()
    griglia = muro.CurtainGrid
    nuove = _Linee(doc, griglia)
    senza = ris[u"senza_linea"]
    create = []          # (verticale, linea, dati della linea)
    for verticale, linee, chiave in ((True, ris[u"linee_v"], u"verticali"),
                                     (False, ris[u"linee_o"], u"orizzontali")):
        for l in linee:
            if l[u"indice"] in senza[chiave]:
                continue
            p = fac.punto(l[u"pos"], fac.altezza / 2.0) if verticale else fac.punto(fac.lunghezza / 2.0, l[u"pos"])
            try:
                create.append((verticale, nuove.aggiungi(p, verticale).Id, l))
            except Exception as ex:
                avvisi.append(u"Linea a %d mm non creata: %s" % (round(l[u"pos"]), _msg(ex)))
    doc.Regenerate()

    # 3. celle unite
    tolti = 0
    for verticale, lid, l in create:
        da_togliere = ris[u"tolti"][u"verticali" if verticale else u"orizzontali"].get(l[u"indice"])
        if not da_togliere:
            continue
        linea = doc.GetElement(lid)
        for seg in list(linea.AllSegmentCurves):
            x, y = fac.coordinate(seg.Evaluate(0.5, True))
            i = _indice(ris[u"righe"], y) if verticale else _indice(ris[u"colonne"], x)
            if i in da_togliere:
                try:
                    linea.RemoveSegment(seg)
                    tolti += 1
                except Exception as ex:
                    avvisi.append(u"Segmento non tolto: %s" % _msg(ex))
    doc.Regenerate()

    # 4. montanti
    classi_m = schema[u"classi"][u"montanti"]
    predef = {True: montante_predefinito(doc, tipo, True), False: montante_predefinito(doc, tipo, False)}
    voluto = {}          # id linea -> tipo voluto (None = nessun montante)
    for verticale, lid, l in create:
        t = _tipo_di(classi_m, l[u"classe"], tipi_m, predef[verticale])
        voluto[chiave_id(lid)] = (verticale, l[u"pos"], t)
        if t is None:
            continue
        linea = doc.GetElement(lid)
        for seg in list(linea.ExistingSegmentCurves):
            try:
                linea.AddMullions(seg, t, True)
            except Exception as ex:
                avvisi.append(u"Montante non messo (%s): %s" % (l[u"classe"], _msg(ex)))
    doc.Regenerate()
    montanti = _sistema_montanti(doc, muro.CurtainGrid, fac, voluto, avvisi)
    doc.Regenerate()

    # 5. pannelli
    classi_p = schema[u"classi"][u"pannelli"]
    pan_predef = pannello_predefinito(doc, tipo)
    pannelli = {}
    griglia = muro.CurtainGrid
    for pid in list(griglia.GetPanelIds()):
        el = doc.GetElement(pid)
        bb = el.get_BoundingBox(None) if el is not None else None
        if bb is None:
            continue
        x, y = fac.coordinate((bb.Min + bb.Max) * 0.5)
        cella = R.trova_cella(ris[u"celle"], ris[u"colonne"], ris[u"righe"], x, y)
        if cella is None:
            avvisi.append(u"Pannello fuori dal ritmo a %d, %d mm" % (round(x), round(y)))
            continue
        t = _tipo_di(classi_p, cella[u"classe"], tipi_p, pan_predef)
        pannelli[cella[u"classe"]] = pannelli.get(cella[u"classe"], 0) + 1
        if t is None or el.GetTypeId() == t.Id:
            continue
        _sblocca(el)
        try:
            griglia.ChangePanelType(el, t)
        except Exception as ex:
            avvisi.append(u"Pannello %s non cambiato in %s: %s" % (cella[u"classe"], chiave_tipo(t), _msg(ex)))

    # 6. schema nel tipo (e non piu' sul muro)
    salva_schema(tipo, schema)
    _togli_schema(muro)
    return {u"tipo": nome_el(tipo), u"lunghezza": round(fac.lunghezza, 1),
            u"altezza": round(fac.altezza, 1), u"da_fine": fac.da_fine, u"curva": fac.tipo_curva,
            u"linee_v": len([c for c in create if c[0]]), u"linee_o": len([c for c in create if not c[0]]),
            u"segmenti_tolti": tolti, u"montanti": montanti, u"pannelli": pannelli, u"avvisi": avvisi}


def _lista_id(ids):
    from System.Collections.Generic import List
    out = List[DB.ElementId]()
    for i in ids:
        out.Add(i)
    return out


def _sistema_montanti(doc, griglia, fac, voluto, avvisi):
    """I montanti interni prendono il tipo della classe della loro linea (anche quelli messi
    da Revit da solo); quelli di classe NESSUNO si tolgono. {tipo: quanti}."""
    linee = [(v, pos, t) for v, pos, t in voluto.values()]
    via = []
    conta = {}
    for mid in list(griglia.GetMullionIds()):
        m = doc.GetElement(mid)
        curva = getattr(m, u"LocationCurve", None)
        if curva is None:
            continue
        verticale = _verticale(curva)
        x, y = fac.coordinate(curva.Evaluate(0.5, True))
        v = x if verticale else y
        trovata = [t for vv, pos, t in linee if vv == verticale and abs(pos - v) <= TOLL_MM]
        if not trovata:
            continue                     # bordo: resta quello del tipo
        t = trovata[0]
        if t is None:
            _sblocca(m)
            via.append(m.Id)
            continue
        if m.GetTypeId() != t.Id:
            _sblocca(m)
            try:
                m.ChangeTypeId(t.Id)
            except Exception as ex:
                avvisi.append(u"Montante non cambiato in %s: %s" % (chiave_tipo(t), _msg(ex)))
                continue
        conta[chiave_tipo(t)] = conta.get(chiave_tipo(t), 0) + 1
    if via:
        doc.Delete(_lista_id(via))
    return conta


def applica(doc, muri, schema, nome=u"CDV Ritmo facciata"):
    """Applica lo stesso schema a ogni muro e alle altre facciate del suo tipo CDV (vedi
    applica_coppie)."""
    return applica_coppie(doc, [(m, schema) for m in muri], nome, stesso_tipo=True)


def _altri_dello_stesso_tipo(doc, tipi, fatti):
    """[(muro, schema)] delle facciate dei tipi {id tipo: schema} non ancora fatte."""
    out = []
    for m in DB.FilteredElementCollector(doc).OfClass(DB.Wall).WhereElementIsNotElementType():
        if chiave_id(m.Id) in fatti or not e_facciata(m):
            continue
        s = tipi.get(chiave_id(m.WallType.Id))
        if s is not None:
            out.append((m, s))
    return out


def applica_coppie(doc, coppie, nome=u"CDV Ritmo facciata", stesso_tipo=False):
    """Applica a ogni muro il suo schema [(muro, schema)] in una transazione sola (si annulla in
    un passo). stesso_tipo=True (Ritmo facciata): il muro va nel tipo del nome dello schema e
    si rifanno anche le altre facciate del progetto di quel tipo ("stesso_tipo" nella voce);
    False (Aggiorna facciata): ogni muro resta nel suo tipo CDV.
    {"muri": [{"muro": id, "report" | "errore"}], "avvisi_revit": [...]}; con un errore su un
    muro gli altri si fanno lo stesso."""
    messaggi = []
    out = []
    tipi_m, tipi_p = tipi_montante(doc), tipi_pannello(doc)
    t = transazione(doc, nome, messaggi)
    t.Start()
    try:
        tipi = {}            # id tipo CDV -> schema, per le altre facciate dello stesso tipo
        fatti = set()

        def uno(muro, schema, altro):
            voce = {u"muro": chiave_id(muro.Id)}
            if altro:
                voce[u"stesso_tipo"] = True
            fatti.add(chiave_id(muro.Id))
            sub = DB.SubTransaction(doc)
            sub.Start()
            try:
                voce[u"report"] = applica_a_muro(doc, muro, schema, tipi_m, tipi_p,
                                                 tieni_tipo=not stesso_tipo or altro)
                sub.Commit()
                tipi[chiave_id(muro.WallType.Id)] = schema
            except Exception as ex:
                sub.RollBack()
                voce[u"errore"] = _msg(ex)
            out.append(voce)

        for muro, schema in coppie:
            uno(muro, schema, False)
        if stesso_tipo:
            for muro, schema in _altri_dello_stesso_tipo(doc, tipi, fatti):
                uno(muro, schema, True)
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return {u"muri": out, u"avvisi_revit": messaggi}


def ha_schema(muro):
    """True se il tipo del muro (o il muro) ha uno schema CDV (senza leggerlo: per la palette)."""
    s = DB.ExtensibleStorage.Schema.Lookup(Guid(GUID_SCHEMA))
    if s is None:
        return False
    for el in (muro.WallType, muro):
        try:
            ent = el.GetEntity(s)
            if ent is not None and ent.IsValid():
                return True
        except Exception:
            pass
    return False


def dati_facciata(fac):
    """Le misure della facciata per la finestra (senza API)."""
    return {u"lunghezza": fac.lunghezza, u"altezza": fac.altezza,
            u"quote_livelli": list(fac.quote_livelli), u"curva": fac.tipo_curva}


def nomi_tipi(doc):
    """{"pannelli": [...], "montanti": [...]} nomi "Famiglia: Tipo" per la finestra."""
    return {u"pannelli": sorted(tipi_pannello(doc)), u"montanti": sorted(tipi_montante(doc))}
