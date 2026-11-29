# -*- coding: utf-8 -*-
from __future__ import unicode_literals

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

import pytest  # noqa: E402

from facciate import catalogo as C  # noqa: E402
from facciate import ritmo as R  # noqa: E402
from facciate import schema as S  # noqa: E402

EPS = 1e-6
M = S.modulo


def misure(tratti):
    return [round(t["a"] - t["da"], 3) for t in tratti]


def moduli(tratti):
    return [t["modulo"] for t in tratti]


def continui(tratti, lunghezza):
    assert abs(tratti[0]["da"]) < EPS
    assert abs(tratti[-1]["a"] - lunghezza) < EPS
    for t, u in zip(tratti, tratti[1:]):
        assert abs(t["a"] - u["da"]) < EPS


# --- divisione migliore -----------------------------------------------------------
def test_migliore_modulo_unico_sceglie_il_numero_piu_vicino():
    r = S.regola([M("A", 1500)], ["A"])
    t = R.posizioni(10000, r)
    continui(t, 10000)
    # 10000/1500 = 6,67: con 7 moduli 1428,6 (piu' vicino a 1500 di 1666,7)
    assert len(t) == 7
    assert all(abs(m - 10000 / 7.0) < 1e-3 for m in misure(t))


def test_migliore_moduli_bloccati_restano_fermi():
    r = S.regola([M("A", 1500), M("B", 600, True)], ["A", "B"], finisci_con=0)
    t = R.posizioni(9000, r)
    continui(t, 9000)
    assert moduli(t)[0] == "A" and moduli(t)[-1] == "A"       # finisce con A: simmetrico
    assert all(abs(m - 600) < EPS for m, i in zip(misure(t), moduli(t)) if i == "B")
    a = [m for m, i in zip(misure(t), moduli(t)) if i == "A"]
    assert max(a) - min(a) < EPS


def test_migliore_tutti_bloccati_errore():
    r = S.regola([M("A", 1500, True)], ["A"])
    with pytest.raises(R.RitmoErrore):
        R.posizioni(10000, r)
    # ma se la misura torna esatta va bene
    assert len(R.posizioni(6000, r)) == 4


def test_migliore_bloccati_che_non_ci_stanno():
    r = S.regola([M("A", 1000), M("B", 3000, True)], ["B", "A"])
    with pytest.raises(R.RitmoErrore):
        R.posizioni(2000, r)


def test_giri_e_posizioni():
    r = S.regola([M("A", 1000), M("B", 500, True)], ["A", "A", "B"])
    t = R.posizioni(5000, r)
    assert [x["pos"] for x in t] == [0, 1, 2, 0, 1, 2]
    assert [x["giro"] for x in t] == [0, 0, 0, 1, 1, 1]


# --- misura fissa ------------------------------------------------------------------
def test_fisso_dall_inizio_taglia_alla_fine():
    r = S.regola([M("A", 1200)], ["A"], R.FISSO)
    t = R.posizioni(5000, r)
    continui(t, 5000)
    assert misure(t) == [1200, 1200, 1200, 1200, 200]
    assert [x["resto"] for x in t] == [False] * 4 + [True]


def test_fisso_dalla_fine_e_scarto():
    r = S.regola([M("A", 1200)], ["A"], R.FISSO, origine=R.FINE)
    assert misure(R.posizioni(5000, r)) == [200, 1200, 1200, 1200, 1200]
    r = S.regola([M("A", 1200)], ["A"], R.FISSO, scarto=300)
    assert misure(R.posizioni(5000, r)) == [300, 1200, 1200, 1200, 1100]


def test_fisso_centrato():
    r = S.regola([M("A", 1200)], ["A"], R.FISSO, origine=R.CENTRO)
    t = R.posizioni(5000, r)
    assert misure(t) == [100, 1200, 1200, 1200, 1200, 100]
    assert t[0]["giro"] == 0          # i giri partono da 0 anche col primo tagliato


def test_fisso_ritagli_corti_uniti():
    r = S.regola([M("A", 1200)], ["A"], R.FISSO, origine=R.CENTRO, resto_minimo=300)
    t = R.posizioni(5000, r)
    continui(t, 5000)
    assert misure(t) == [1300, 1200, 1200, 1300]
    assert t[0]["resto"] and t[-1]["resto"]


def test_fisso_piu_corto_del_motivo():
    r = S.regola([M("A", 1200)], ["A"], R.FISSO, origine=R.CENTRO)
    assert misure(R.posizioni(800, r)) == [800]


# --- ripetizioni -------------------------------------------------------------------
def test_ripetizioni():
    r = S.regola([M("A", 1000), M("B", 500, True)], ["A", "B"], R.RIPETIZIONI, ripetizioni=3)
    t = R.posizioni(6000, r)
    continui(t, 6000)
    assert moduli(t) == ["A", "B"] * 3
    assert misure(t) == [1500, 500] * 3


# --- righe sui livelli -----------------------------------------------------------
def test_fasce_sui_livelli():
    assert R.fasce(9000, [0, 3000, 6000, 9000, 12000]) == [(0, 3000), (3000, 6000), (6000, 9000)]
    assert R.fasce(9000, [3000], offset=-100) == [(0, 2900), (2900, 9000)]


def test_righe_ripartono_in_ogni_piano():
    r = S.regola([M("P", 900, True), M("V", 2100)], ["P", "V"], livelli=S.livelli(True))
    t = R.righe(7000, r, [0, 3500, 7000])
    continui(t, 7000)
    assert moduli(t) == ["P", "V", "P", "V"]
    assert [x["piano"] for x in t] == [0, 0, 1, 1]
    assert misure(t) == [900, 2600, 900, 2600]


def test_linee_classi_e_marcapiano():
    r = S.regola([M("P", 900, True), M("V", 2100)], ["P", "V"], livelli=S.livelli(True))
    t = R.righe(7000, r, [3500])
    lin = R.linee(t, ["parapetto"], R.TRAVERSO)
    assert [(round(x["pos"]), x["classe"]) for x in lin] == [
        (900, "parapetto"), (3500, R.MARCAPIANO), (4400, "parapetto")]


# --- celle e unioni ---------------------------------------------------------------
def parapetto_continuo():
    return [s for s in C.preimpostati() if s["nome"] == "Parapetto continuo"][0]


def test_classi_delle_celle():
    s = [s for s in C.preimpostati() if s["nome"] == "A-B alternato"][0]
    ris = R.calcola(s, 9000, 3000)
    per_modulo = dict((ris["colonne"][c["col"][0]]["modulo"], c["classe"]) for c in ris["celle"])
    assert per_modulo == {"A": "vetro", "B": "cieco"}


def test_classe_cella_ordine():
    celle = {"0,1": "x", "0,*": "y", "*,1": "z"}
    assert R.classe_cella(celle, 0, 1) == "x"
    assert R.classe_cella(celle, 0, 0) == "y"
    assert R.classe_cella(celle, 2, 1) == "z"
    assert R.classe_cella(celle, 2, 0) == "vetro"


def test_unioni_per_giro_e_segmenti_tolti():
    s = parapetto_continuo()
    ris = R.calcola(s, 8100, 3000)       # 6 colonne da 1350 = due giri A A B
    assert len(ris["colonne"]) == 6
    unite = [c for c in ris["celle"] if c["col"][0] != c["col"][1]]
    assert [c["col"] for c in unite] == [[0, 2], [3, 5]]   # non scavalca il giro
    assert all(c["riga"] == [0, 0] and c["classe"] == "cieco" for c in unite)
    tolti = ris["tolti"]["verticali"]
    assert tolti == {0: [0], 1: [0], 3: [0], 4: [0]}       # la linea 2 (fra i giri) resta
    assert ris["senza_linea"]["verticali"] == []
    assert len(ris["celle"]) == 2 + 6                       # 2 parapetti + 6 vetri sopra


def test_unione_su_tutta_l_altezza_non_crea_la_linea():
    s = S.nuovo(S.regola([M("A", 1000)], ["A", "A"]), S.regola([M("V", 3000)], ["V"]),
                unioni=[{"colonne": [0, 1], "righe": [0, 0]}])
    ris = R.calcola(s, 4000, 3000)
    assert sorted(ris["senza_linea"]["verticali"]) == [0, 2]


def test_trova_cella():
    s = parapetto_continuo()
    ris = R.calcola(s, 8100, 3000)
    c = R.trova_cella(ris["celle"], ris["colonne"], ris["righe"], 2000, 400)
    assert c["col"] == [0, 2] and c["classe"] == "cieco"
    c = R.trova_cella(ris["celle"], ris["colonne"], ris["righe"], 2000, 2000)
    assert c["col"] == [1, 1] and c["classe"] == "vetro"
    assert R.trova_cella(ris["celle"], ris["colonne"], ris["righe"], 9000, 400) is None


def test_resto_prende_la_sua_classe():
    s = [s for s in C.preimpostati() if s["nome"] == "Griglia fissa centrata"][0]
    ris = R.calcola(s, 5000, 2400)
    prima = [c for c in ris["celle"] if c["col"][0] == 0]
    assert all(c["classe"] == "cieco" for c in prima)


# --- schema --------------------------------------------------------------------------
def test_sequenza_scritta_a_mano():
    assert S.leggi_sequenza("A A B") == ["A", "A", "B"]
    assert S.leggi_sequenza("A,A-B") == ["A", "A", "B"]
    assert S.leggi_sequenza("AAB", ["A", "B"]) == ["A", "A", "B"]
    assert S.leggi_sequenza("AB", ["AB", "A"]) == ["AB"]
    assert S.scrivi_sequenza(["A", "B"]) == "A B"


def test_json_andata_e_ritorno_e_classi():
    for s in C.preimpostati():
        assert S.normalizza(S.from_json(S.to_json(s))) == s
        pan, mon = S.classi_usate(s)
        assert set(pan) <= set(s["classi"]["pannelli"])
        assert set(mon) <= set(s["classi"]["montanti"])


def test_errori():
    s = S.nuovo(S.regola([M("A", 1000), M("A", 500)], ["A", "C"]), S.regola([M("V", 0)], ["V"]))
    err = S.errori(s)
    assert any("stesso nome" in e for e in err)
    assert any("C" in e for e in err)
    assert any("misura" in e for e in err)
    with pytest.raises(S.SchemaErrore):
        S.from_json("{rotto")


def test_errori_sulla_facciata_vera():
    s = S.nuovo(S.regola([M("A", 1500, True)], ["A"]), S.regola([M("V", 3000)], ["V"]))
    assert S.errori(s, 10000, 3000)
    assert not S.errori(s, 9000, 3000)


def test_preimpostati_si_calcolano():
    for s in C.preimpostati():
        assert not S.errori(s, 12000, 7000, [3500]), s["nome"]
        assert S.descrizione(s)


def test_schemi_utente():
    base = tempfile.mkdtemp()
    try:
        s = C.preimpostati()[2]
        p = C.salva_schema(s, base)
        assert [x for _p, x in C.schemi_utente(base)] == [s]
        C.elimina_schema(p)
        assert C.schemi_utente(base) == []
    finally:
        shutil.rmtree(base)


# --- modifiche dalla finestra -------------------------------------------------------
def test_aggiungi_e_togli_moduli():
    r = S.regola([M("A", 1500)], ["A"])
    assert S.aggiungi_modulo(r) == "B"
    assert r["sequenza"] == ["A", "B"] and r["moduli"][-1]["misura"] == 1500
    r["finisci_con"] = 1
    S.togli_modulo(r, "B")
    assert r["sequenza"] == ["A"] and r["finisci_con"] is None
    with pytest.raises(S.SchemaErrore):
        S.togli_modulo(r, "A")


def test_imposta_sequenza():
    r = S.regola([M("A", 1500), M("B", 600)], ["A"], finisci_con=0)
    S.imposta_sequenza(r, "ABA")
    assert r["sequenza"] == ["A", "B", "A"]


def test_classe_cella_per_ambito():
    s = S.nuovo(S.regola([M("A", 1000)], ["A", "A"]), S.regola([M("V", 1000)], ["V", "V"]))
    S.imposta_classe_cella(s, 0, 1, "cieco")
    assert s["celle"] == {"0,1": "cieco"}
    S.imposta_classe_cella(s, 0, 0, "apribile", S.COLONNA)
    assert s["celle"] == {"0,*": "apribile"}
    S.imposta_classe_cella(s, 1, 1, "cieco", S.RIGA)
    assert R.classe_cella(s["celle"], 0, 1) == "cieco"      # vince la riga scelta dopo
    assert R.classe_cella(s["celle"], 0, 0) == "apribile"
    assert set(s["classi"]["pannelli"]) == {"vetro", "cieco", "apribile"}


def test_classi_non_usate_si_tolgono_e_i_tipi_restano():
    s = S.nuovo(S.regola([M("A", 1000)], ["A"]), S.regola([M("V", 1000)], ["V"]))
    S.imposta_classe_cella(s, 0, 0, "cieco")
    s["classi"]["pannelli"]["cieco"] = "Pannello: Pieno"
    S.imposta_classe_linea(s, "colonne", 0, "lesena")
    assert s["linee"]["colonne"] == ["lesena"]
    assert s["classi"]["pannelli"]["cieco"] == "Pannello: Pieno"
    S.imposta_classe_cella(s, 0, 0, "vetro")
    assert "cieco" not in s["classi"]["pannelli"]
    assert "lesena" in s["classi"]["montanti"]


def test_unisci_e_separa():
    s = S.nuovo(S.regola([M("A", 1000)], ["A", "A", "A"]), S.regola([M("V", 1000)], ["V", "V"]))
    S.unisci(s, (0, 1), (0, 0))
    S.unisci(s, (2, 1), (1, 1))
    assert len(s["unioni"]) == 2
    S.unisci(s, (1, 2), (0, 1))          # si sovrappone a tutte e due
    assert s["unioni"] == [{"colonne": [1, 2], "righe": [0, 1]}]
    S.separa(s, 2, 0)
    assert s["unioni"] == []


# --- anteprima ----------------------------------------------------------------------
from facciate import anteprima as AN  # noqa: E402


def test_colori_diversi_per_classi_nuove():
    ordine = ["vetro", "x", "y"]
    assert AN.colore_pannello("vetro", ordine) == AN.COLORI_PANNELLI["vetro"]
    assert AN.colore_pannello("x", ordine) != AN.colore_pannello("y", ordine)


def test_scala_centrata():
    sc, ox, oy = AN.scala(10000, 5000, 1100, 600, (50, 50, 50, 50))
    assert abs(sc - 0.1) < EPS and abs(ox - 50) < EPS and abs(oy - 550) < EPS


def test_elemento_in_punto():
    ris = R.calcola(parapetto_continuo(), 8100, 3000)
    tipo, l = AN.elemento_in_punto(ris, 1355, 2000, 20)
    assert tipo == "verticale" and abs(l["pos"] - 1350) < EPS
    tipo, l = AN.elemento_in_punto(ris, 500, 905, 20)
    assert tipo == "orizzontale" and abs(l["pos"] - 900) < EPS
    tipo, c = AN.elemento_in_punto(ris, 500, 400, 20)
    assert tipo == "cella" and c["col"] == [0, 2]
    assert AN.elemento_in_punto(ris, 9000, 400, 20) is None


def test_segmenti_e_linee_che_restano():
    ris = R.calcola(parapetto_continuo(), 8100, 3000)
    l0 = ris["linee_v"][0]
    assert AN.segmenti(ris, "verticale", l0) == [(900, 3000)]   # tolto il pezzo nel parapetto
    assert AN.linea_esiste(ris, "verticale", l0)


def test_descrizioni_e_riquadro():
    ris = R.calcola(parapetto_continuo(), 8100, 7000, [3500])
    c = [c for c in ris["celle"] if c["col"] == [0, 2]][0]
    assert "unite" in AN.descrizione_cella(ris, c)
    assert AN.posizioni_cella(ris, c) == (0, 0)
    liv = [l for l in ris["linee_o"] if AN.sul_livello(ris, l)]
    assert len(liv) == 1 and "livello" in AN.descrizione_linea(ris, "orizzontale", liv[0])
    vetri = [c for c in ris["celle"] if c["riga"] == [1, 1] and c["col"][0] < 3]
    assert AN.riquadro_selezione(ris, vetri) == ((0, 2), (1, 1))
    due_giri = [c for c in ris["celle"] if c["riga"] == [1, 1] and c["col"][0] in (2, 3)]
    assert AN.riquadro_selezione(ris, due_giri) is None


def test_quote_solo_dove_c_e_posto():
    ris = R.calcola(parapetto_continuo(), 8100, 3000)
    assert len(AN.quote(ris["colonne"], 0.1)) == 6
    assert AN.quote(ris["colonne"], 0.01) == []


# --- tipo di Revit del ritmo ---------------------------------------------------------
def test_nome_tipo_dal_nome_dello_schema():
    assert S.nome_tipo("A-B alternato", "Facciata continua") == "A-B alternato CDV"
    assert S.nome_tipo("Ingresso", "Vecchio CDV") == "Ingresso CDV"
    assert S.nome_tipo("Ingresso CDV", "Vecchio") == "Ingresso CDV"


def test_nome_tipo_senza_nome_o_aggiorna_tiene_il_tipo():
    assert S.nome_tipo("", "Facciata continua") == "Facciata continua CDV"
    assert S.nome_tipo("  ", "Ingresso CDV") == "Ingresso CDV"
    assert S.nome_tipo("Altro", "Ingresso CDV", tieni=True) == "Ingresso CDV"
    assert S.nome_tipo("Altro", "Facciata continua", tieni=True) == "Altro CDV"


def test_nome_tipo_senza_caratteri_vietati():
    assert S.nome_tipo("Piano [1]: nord?", "x") == "Piano -1-- nord- CDV"


def test_testo_tipo():
    assert "nuovo" in S.testo_tipo("A CDV")
    assert S.testo_tipo("A CDV", 2, 2) == 'Tipo di Revit "A CDV"'
    assert "anche 1 altra facciata" in S.testo_tipo("A CDV", 3, 2)
    assert "anche 4 altre facciate" in S.testo_tipo("A CDV", 4, 0)


# --- casi limite trovati provando a tappeto ---------------------------------------------
def test_fisso_copre_sempre_tutta_la_facciata():
    r = S.regola([M("A", 1500), M("B", 1200), M("C", 1500, True)], ["A", "C", "B", "B", "A"],
                 R.FISSO, origine=R.CENTRO, resto_minimo=200)
    t = R.posizioni(1501, r)
    assert t[0]["da"] == 0 and t[-1]["a"] == 1501
    assert all(abs(a["a"] - b["da"]) < EPS for a, b in zip(t, t[1:]))


def test_fisso_su_facciata_piu_corta_di_un_pezzo():
    t = R.posizioni(30, S.regola([M("A", 50)], ["A"], R.FISSO, origine=R.CENTRO))
    assert [(x["da"], x["a"]) for x in t] == [(0, 30)]


def test_fisso_niente_listelli_ai_bordi():
    t = R.posizioni(12003, S.regola([M("A", 1500)], ["A"], R.FISSO))
    assert misure(t)[-1] == 1503 and len(t) == 8


def test_livelli_vicini_contano_come_uno():
    assert R.fasce(7000, [3500, 3540, 5000, 5002]) == [(0, 3500), (3500, 5000), (5000, 7000)]
    assert R.fasce(7000, [50, 6950]) == [(0, 7000)]


def test_piano_troppo_basso_per_il_motivo_diventa_una_riga():
    r = S.regola([M("P", 900, True), M("V", 2000)], ["P", "V"], livelli=S.livelli(True))
    avvisi = []
    t = R.righe(3300, r, [0, 3100], avvisi)
    assert t[-1]["da"] == 3100 and t[-1]["a"] == 3300 and t[-1]["resto"]
    assert len(avvisi) == 1 and "Piano 2" in avvisi[0]
    with pytest.raises(R.RitmoErrore):
        R.righe(200, r, [])          # senza piani l'errore resta


def test_calcola_dice_gli_avvisi():
    s = S.nuovo(S.regola([M("A", 1500)], ["A"]),
                S.regola([M("P", 900, True), M("V", 2000)], ["P", "V"], livelli=S.livelli(True)))
    ris = R.calcola(s, 6000, 3300, [0, 3100])
    assert ris["avvisi"] and not S.errori(s, 6000, 3300, [0, 3100])


def test_nome_da_tipo():
    assert S.nome_da_tipo("Ingresso nord CDV") == "Ingresso nord"
    assert S.nome_da_tipo("Facciata continua") is None
    assert S.nome_da_tipo(" CDV") is None
    # andata e ritorno: il tipo resta lo stesso
    assert S.nome_tipo(S.nome_da_tipo("Ingresso nord CDV"), "Ingresso nord CDV") == "Ingresso nord CDV"


def test_tipo_duplicato_in_revit_resta_lui():
    # "Ingresso CDV 2": duplicato in Revit, ha il ritmo dentro ma non finisce con CDV
    assert S.nome_da_tipo("Ingresso CDV 2", ha_ritmo=True) == "Ingresso CDV 2"
    assert S.nome_da_tipo("Ingresso CDV 2") is None
    assert S.nome_tipo("Ingresso CDV 2", "Ingresso CDV 2", ha_ritmo=True) == "Ingresso CDV 2"
    assert S.nome_tipo("", "Ingresso CDV 2", ha_ritmo=True) == "Ingresso CDV 2"
    assert S.nome_tipo("Altro", "Ingresso CDV 2", ha_ritmo=True) == "Altro CDV"
    # un tipo qualunque col nome uguale non diventa CDV senza copia
    assert S.nome_tipo("Facciata continua", "Facciata continua") == "Facciata continua CDV"
    # rinominato "Ingresso nord CDV": il nome mostrato riporta allo stesso tipo
    assert S.nome_tipo("Ingresso nord", "Ingresso nord CDV", ha_ritmo=True) == "Ingresso nord CDV"


# --- percorso lungo le curve (facciate curve) ----------------------------------------
import math  # noqa: E402

from facciate import percorso as P  # noqa: E402


def test_percorso_su_mezzo_cerchio():
    r = 8000.0
    p = P.Percorso(P.campiona(lambda t: (r * math.cos(math.pi * t), r * math.sin(math.pi * t)), 512))
    assert abs(p.lunghezza - math.pi * r) < 1.0
    assert abs(p.ascissa(0.5) - p.lunghezza / 2) < 1e-6
    assert abs(p.parametro(p.lunghezza / 4) - 0.25) < 1e-6


def test_percorso_su_ellisse_andata_e_ritorno():
    a, b = 9000.0, 5000.0
    p = P.Percorso(P.campiona(lambda t: (a * math.cos(math.pi * t), b * math.sin(math.pi * t))))
    s = [p.ascissa(i / 20) for i in range(21)]
    assert all(y > x for x, y in zip(s, s[1:]))
    for i in range(21):
        assert abs(p.parametro(p.ascissa(i / 20)) - i / 20) < 1e-9
    # sull'ellisse il parametro non va con la lunghezza
    assert abs(p.ascissa(0.25) - p.lunghezza / 4) > 100


def test_percorso_su_retta_e_fuori_dai_bordi():
    p = P.Percorso([(0, 0, 0), (1, 3000, 4000)])
    assert p.lunghezza == 5000 and p.parametro(2500) == 0.5
    assert p.parametro(-10) == 0 and p.parametro(6000) == 1
    with pytest.raises(P.PercorsoErrore):
        P.Percorso([(0, 0, 0)])
