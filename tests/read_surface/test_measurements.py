"""Tests de `boilerack.read_surface.measurements` — §4.2 et §7.2 de C7-B."""

from __future__ import annotations

import ast
import pathlib

import pytest

from boilerack.read_surface import measurements as measurements_module
from boilerack.read_surface.measurements import (
    V1_MEASUREMENTS,
    MeasurementSpec,
    check_snapshot_period,
    default_fresh_max,
)
from boilerack.read_surface.topics import TELEMETRY_SUFFIXES

#: Transcription independante de la table normative §4.2, ecrite ici a la main
#: pour que le test ne se contente pas de relire la declaration qu'il verifie.
_TABLE = (
    ("outdoor_temperature", "getTempA", "telemetry/temperatures/outdoor", 30, 90),
    ("supply_temperature", "getTempKist", "telemetry/temperatures/supply", 30, 90),
    ("dhw_temperature", "getTempWWist", "telemetry/temperatures/dhw", 30, 90),
    ("dhw_setpoint", "getTempWWsoll", "telemetry/dhw/setpoint", 60, 180),
    ("heating_setpoint", "getTempRaumNorSollM1", "telemetry/heating/setpoint", 60, 180),
    (
        "heating_reduced_reference",
        "getTempRaumRedSollM1",
        "telemetry/heating/reduced_reference",
        60,
        180,
    ),
    ("heating_curve_slope", "getNeigungM1", "telemetry/heating/curve/slope", 60, 180),
    ("heating_curve_shift", "getNiveauM1", "telemetry/heating/curve/shift", 60, 180),
    ("burner_modulation", "getBrennerStatus", "telemetry/burner/modulation", 30, 90),
    ("burner_state", "getBrennerStatus", "telemetry/burner/state", 30, 90),
)


def _spec(**surcharges: object) -> MeasurementSpec:
    base: dict[str, object] = {
        "role": "r",
        "read": "getX",
        "suffix": "telemetry/x",
        "period_s": 30,
        "fresh_max_s": 90,
    }
    base.update(surcharges)
    return MeasurementSpec(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Conformite de la surface v1
# ---------------------------------------------------------------------------


def test_dix_mesures_exactement() -> None:
    assert len(V1_MEASUREMENTS) == 10


def test_autorite_immutable() -> None:
    assert isinstance(V1_MEASUREMENTS, tuple)


def test_contenu_et_ordre_exacts() -> None:
    obtenu = tuple(
        (s.role, s.read, s.suffix, s.period_s, s.fresh_max_s) for s in V1_MEASUREMENTS
    )
    assert obtenu == _TABLE


@pytest.mark.parametrize("attendu", _TABLE, ids=[t[0] for t in _TABLE])
def test_chaque_mesure_du_contrat(attendu: tuple[str, str, str, int, int]) -> None:
    role, read, suffix, period, fresh = attendu
    spec = next(s for s in V1_MEASUREMENTS if s.role == role)
    assert (spec.read, spec.suffix, spec.period_s, spec.fresh_max_s) == (
        read,
        suffix,
        period,
        fresh,
    )


def test_suffixes_identiques_et_ordonnes_comme_c7c1() -> None:
    """Garde contre toute derive entre la declaration et l'autorite close de §11."""
    assert tuple(s.suffix for s in V1_MEASUREMENTS) == TELEMETRY_SUFFIXES


def test_roles_uniques() -> None:
    roles = [s.role for s in V1_MEASUREMENTS]
    assert len(set(roles)) == 10


def test_suffixes_uniques() -> None:
    suffixes = [s.suffix for s in V1_MEASUREMENTS]
    assert len(set(suffixes)) == 10


def test_une_seule_commande_est_partagee_en_v1() -> None:
    """Le contrat n'interdit pas le partage : §4.3 s'en sert, une seule fois.

    Les deux grandeurs du brulleur viennent d'une meme lecture,
    `getBrennerStatus`, l'une brute et l'autre projetee. Neuf commandes
    distinctes servent donc dix mesures — et le publieur memoise la lecture par
    cycle pour que ce partage ne coute pas une seconde invocation.
    """
    readings = [s.read for s in V1_MEASUREMENTS]
    assert len(readings) == 10
    assert len(set(readings)) == 9
    partagees = {r for r in readings if readings.count(r) > 1}
    assert partagees == {"getBrennerStatus"}


def test_seuils_conformes_a_la_regle_trois_fois_p() -> None:
    for spec in V1_MEASUREMENTS:
        assert spec.fresh_max_s == default_fresh_max(spec.period_s)


def test_periodes_du_contrat() -> None:
    """Cinq mesures a 30 s, cinq a 60 s (§4.2, §4.3).

    Les deux grandeurs du brulleur suivent la cadence des temperatures — 30 s :
    la modulation change vite, et le pont historique la publiait deja a cette
    cadence.
    """
    periodes = [s.period_s for s in V1_MEASUREMENTS]
    assert periodes.count(30) == 5
    assert periodes.count(60) == 5


def test_plus_petit_seuil_de_fraicheur() -> None:
    """Utile a §7.4, applique en C7-C3 : la republication doit lui rester inferieure."""
    assert min(s.fresh_max_s for s in V1_MEASUREMENTS) == 90


def test_les_deux_mesures_de_brulleur_et_leur_projection() -> None:
    """§4.3 amende : les deux grandeurs du brulleur sont reintegrees.

    `burner_state` est une projection BINAIRE NUMERIQUE — `0.0` / `1.0` —, et
    jamais un texte : §4.5 impose un payload numerique, et il n'est pas amende.
    """
    from boilerack.read_surface.measurements import Projection, apply_projection

    par_role = {s.role: s for s in V1_MEASUREMENTS}
    assert par_role["burner_modulation"].projection is Projection.IDENTITY
    assert par_role["burner_state"].projection is Projection.POSITIVE_TO_BINARY
    assert par_role["burner_modulation"].suffix == "telemetry/burner/modulation"
    assert par_role["burner_state"].suffix == "telemetry/burner/state"

    assert apply_projection(Projection.POSITIVE_TO_BINARY, 0.0) == 0.0
    assert apply_projection(Projection.POSITIVE_TO_BINARY, -1.0) == 0.0
    assert apply_projection(Projection.POSITIVE_TO_BINARY, 0.0001) == 1.0
    assert apply_projection(Projection.POSITIVE_TO_BINARY, 37.5) == 1.0
    assert apply_projection(Projection.IDENTITY, 37.5) == 37.5


# ---------------------------------------------------------------------------
# `default_fresh_max`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("period", "attendu"), [(1, 3), (30, 90), (60, 180)])
def test_default_fresh_max(period: int, attendu: int) -> None:
    assert default_fresh_max(period) == attendu


@pytest.mark.parametrize("period", [0, -1, -30])
def test_default_fresh_max_refuse_une_periode_non_positive(period: int) -> None:
    with pytest.raises(ValueError, match="strictement positif"):
        default_fresh_max(period)


@pytest.mark.parametrize("period", [True, False, 30.0, "30", None])
def test_default_fresh_max_refuse_un_type_invalide(period: object) -> None:
    with pytest.raises(ValueError, match="doit etre un entier"):
        default_fresh_max(period)  # type: ignore[arg-type]


def test_default_fresh_max_respecte_toujours_l_invariant() -> None:
    for period in (1, 7, 30, 60, 3600):
        assert default_fresh_max(period) > period


# ---------------------------------------------------------------------------
# Invariants generiques d'une mesure
# ---------------------------------------------------------------------------


def test_declaration_valide_acceptee() -> None:
    spec = _spec()
    assert (spec.role, spec.period_s, spec.fresh_max_s) == ("r", 30, 90)


@pytest.mark.parametrize("field_label", ["role", "read", "suffix"])
@pytest.mark.parametrize("value", ["", None, 7, b"x"])
def test_chaines_obligatoires(field_label: str, value: object) -> None:
    with pytest.raises(ValueError, match="chaine non vide"):
        _spec(**{field_label: value})


@pytest.mark.parametrize("field_label", ["period_s", "fresh_max_s"])
@pytest.mark.parametrize("value", [True, False, 30.0, "30", None])
def test_entiers_obligatoires_booleens_refuses(field_label: str, value: object) -> None:
    with pytest.raises(ValueError, match="doit etre un entier"):
        _spec(**{field_label: value})


@pytest.mark.parametrize("period", [0, -5])
def test_periode_strictement_positive(period: int) -> None:
    with pytest.raises(ValueError, match="strictement positif"):
        _spec(period_s=period, fresh_max_s=999)


@pytest.mark.parametrize("seuil", [0, -5])
def test_seuil_strictement_positif(seuil: int) -> None:
    with pytest.raises(ValueError, match="strictement positif"):
        _spec(fresh_max_s=seuil)


@pytest.mark.parametrize("seuil", [30, 29, 1])
def test_seuil_doit_depasser_strictement_la_periode(seuil: int) -> None:
    """§7.2 : « `fresh_max` **MUST** etre strictement superieur a `P` »."""
    with pytest.raises(ValueError, match="strictement superieur"):
        _spec(period_s=30, fresh_max_s=seuil)


def test_seuil_juste_au_dessus_accepte() -> None:
    assert _spec(period_s=30, fresh_max_s=31).fresh_max_s == 31


def test_seuil_personnalise_accepte() -> None:
    """§7.2 : `fresh_max` **MAY** etre configure par mesure."""
    assert _spec(period_s=30, fresh_max_s=45).fresh_max_s == 45


def test_declaration_gelee() -> None:
    spec = _spec()
    with pytest.raises(Exception):
        spec.role = "autre"  # type: ignore[misc]


def test_aucun_champ_supplementaire() -> None:
    """Ni unite, ni type metier, ni forme, ni valeur, ni bornes, ni tolerance."""
    import dataclasses

    champs = {f.name for f in dataclasses.fields(MeasurementSpec)}
    assert champs == {
        "role",
        "read",
        "suffix",
        "period_s",
        "fresh_max_s",
        "projection",
    }


# ---------------------------------------------------------------------------
# Absence d'effet de bord
# ---------------------------------------------------------------------------

_INTERDITS = {
    "paho",
    "socket",
    "subprocess",
    "threading",
    "asyncio",
    "time",
    "os",
    "pathlib",
    "json",
}


def _modules_importes(module: object) -> set[str]:
    source = pathlib.Path(module.__file__).read_text(encoding="utf-8")  # type: ignore[arg-type]
    noms: set[str] = set()
    for noeud in ast.walk(ast.parse(source)):
        if isinstance(noeud, ast.Import):
            noms.update(alias.name.split(".")[0] for alias in noeud.names)
        elif isinstance(noeud, ast.ImportFrom) and noeud.module:
            noms.add(noeud.module.split(".")[0])
    return noms


def test_module_sans_dependance_technique() -> None:
    assert _modules_importes(measurements_module) & _INTERDITS == set()


def test_module_ne_depend_d_aucune_autre_partie_du_projet() -> None:
    assert "boilerack" not in _modules_importes(measurements_module)


# ---------------------------------------------------------------------------
# Borne de republication (§7.4) — autorite unique, partagee
# ---------------------------------------------------------------------------

#: Surfaces artificielles a bornes distinctes de celle de la v1. Elles rendent
#: le test sensible a toute constante codee en dur, dans les DEUX sens.
_BORNE_BASSE = (
    MeasurementSpec(role="x", read="getX", suffix="telemetry/x", period_s=10, fresh_max_s=40),
)
_BORNE_HAUTE = (
    MeasurementSpec(role="y", read="getY", suffix="telemetry/y", period_s=60, fresh_max_s=200),
)


@pytest.mark.parametrize("period", [1, 30, 89, 90])
def test_periode_sous_la_borne_v1_acceptee(period: int) -> None:
    assert check_snapshot_period(V1_MEASUREMENTS, period) is None


@pytest.mark.parametrize("period", [91, 120, 10_000])
def test_periode_au_dessus_de_la_borne_v1_refusee(period: int) -> None:
    with pytest.raises(ValueError, match="snapshot_period_s"):
        check_snapshot_period(V1_MEASUREMENTS, period)


def test_le_message_nomme_la_periode_et_la_borne() -> None:
    with pytest.raises(ValueError) as capture:
        check_snapshot_period(V1_MEASUREMENTS, 91)
    message = str(capture.value)
    assert "91" in message
    assert "90" in message


@pytest.mark.parametrize(
    ("specs", "period", "accepte"),
    [
        (_BORNE_BASSE, 40, True),
        (_BORNE_BASSE, 41, False),
        (_BORNE_HAUTE, 200, True),
        (_BORNE_HAUTE, 201, False),
        (_BORNE_HAUTE, 120, True),
    ],
)
def test_la_borne_suit_les_specs_et_non_une_constante(specs, period, accepte) -> None:
    """La borne est DYNAMIQUE. Une constante `90` trahirait dans un sens ou
    dans l'autre : elle accepterait 41 sur la surface basse, et refuserait 120
    sur la surface haute."""
    if accepte:
        assert check_snapshot_period(specs, period) is None
    else:
        with pytest.raises(ValueError):
            check_snapshot_period(specs, period)


def test_surface_vide_ne_borne_rien() -> None:
    """Comportement etabli par C7-C3B et conserve a l'identique : sans mesure,
    aucune borne n'existe, donc rien n'est verifie."""
    assert check_snapshot_period((), 10_000) is None


def test_une_seule_mesure_borne_toute_la_surface() -> None:
    """C'est le PLUS PETIT `fresh_max_s` qui borne, pas une moyenne."""
    melange = _BORNE_BASSE + _BORNE_HAUTE
    assert check_snapshot_period(melange, 40) is None
    with pytest.raises(ValueError):
        check_snapshot_period(melange, 41)


def test_l_autorite_est_exportee() -> None:
    """Elle doit etre publique : le chargeur de configuration l'appelle."""
    assert "check_snapshot_period" in measurements_module.__all__


def test_le_publieur_delegue_a_l_autorite() -> None:
    """Verifie sur la source : le publieur ne doit pas garder sa propre copie.

    Une seconde ecriture de la regle divergerait au premier changement de la
    surface, et la validation de configuration cesserait d'etre fidele.
    """
    import ast
    import inspect

    from boilerack.read_surface import publisher as module_publieur

    source = inspect.getsource(module_publieur)
    assert "check_snapshot_period" in source
    corps = ast.unparse(ast.parse(inspect.getsource(module_publieur.ReadSurfacePublisher)))
    assert "fresh_max_s" not in corps, "le publieur ne doit plus recalculer la borne"
