"""Chargement et validation de la configuration utilisateur (lot C10).

Traduit un fichier TOML et l'environnement en un `RuntimeConfig` pret a etre
execute, ou refuse en nommant la faute. Implemente le contrat
`docs/design/c10-user-interface.md`.

DEUX SOURCES DISJOINTES
    Le fichier porte **toute** la configuration durable ; l'environnement porte
    ce qui n'y a pas sa place. Il n'y a donc aucune precedence a arbitrer : une
    cle ne peut pas venir des deux endroits. Boilerack ne balaie pas
    l'environnement, n'y refuse aucune variable inconnue, et ne lit aucun
    fichier `.env` : l'environnement du processus ne lui appartient pas.

    DEUX variables sont lues, et deux seulement, chacune nommement :

        BOILERACK_MQTT_PASSWORD      le SECRET MQTT
        BOILERACK_G2_EVIDENCE_DIR    l'INTERRUPTEUR DE CAMPAGNE `G.2`

    Elles sont de nature differente, et le module ne les traite pas de la meme
    facon. La premiere est un secret : elle n'est ni journalisee, ni incluse
    dans un message. La seconde n'en est pas un : c'est un chemin d'atelier,
    ephemere, inerte s'il est absent ou vide, contracte par
    `docs/design/g2-sortie-preuve-transport.md` §5.2.

    Aucune n'a de precedence sur l'autre, et aucune ne peut venir du fichier :
    le schema ferme du TOML n'en porte ni l'une ni l'autre.

SCHEMA FERME
    Quatre tables, quatorze cles, et rien d'autre : `mqtt` (6), `vclient` (4),
    `read_surface` (3), `transaction_surface` (1). Toute table ou cle inconnue est
    refusee. Cette strictesse est legitime parce que Boilerack possede
    integralement son schema : elle transforme une faute de frappe silencieuse,
    qui laisserait un reglage sans effet, en une erreur immediate et nommee.

TYPES TOML, PAS TYPES PYTHON
    TOML distingue nativement entier, flottant, booleen et chaine. Les
    verifications portent donc sur le type **exact** : `type(v) is int`, et non
    `isinstance`, parce que `bool` est une sous-classe de `int` en Python et que
    `False == 0` est vrai. Sans cette rigueur, `port = true` passerait pour un
    entier et `heartbeat_period_s = false` desactiverait silencieusement le
    battement.

AUCUNE ENTREE-SORTIE D'INFRASTRUCTURE
    Ce module lit un fichier et l'environnement. Il n'ouvre aucune
    socket, ne resout aucun nom d'hote, ne lance aucun processus et ne verifie
    pas l'existence de l'executable `vclient` : ce sont des verifications
    d'infrastructure, et elles echoueraient pour de mauvaises raisons. Il ne
    lance jamais le runtime.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Callable, Final, Mapping, TypeVar

from boilerack.adapters.config import MqttConfig, VclientConfig
from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import check_snapshot_period
from boilerack.runtime import RuntimeConfig, TransactionSurfaceConfig

__all__ = [
    "ConfigurationError",
    "EVIDENCE_DIR_ENV_VAR",
    "PASSWORD_ENV_VAR",
    "load_config",
]

#: Variable d'environnement portant le SECRET MQTT. Le prefixe reprend le nom
#: de distribution, ce qui evite toute collision sur une machine partagee ; le
#: segment intermediaire nomme le sous-systeme. Nom PUBLIC : il ne changera plus.
#:
#: C'est l'une des DEUX variables lues ; l'autre est `EVIDENCE_DIR_ENV_VAR`
#: ci-dessous. Voir DEUX SOURCES DISJOINTES en tete de module.
PASSWORD_ENV_VAR: Final = "BOILERACK_MQTT_PASSWORD"

#: Variable d'environnement de l'INTERRUPTEUR DE CAMPAGNE `G.2`. Sa valeur est
#: le repertoire d'atelier ou le puits de preuve depose la signature brute des
#: ecritures ; ABSENTE, aucun puits n'est construit et rien n'est ecrit.
#:
#: Ce n'est PAS un secret, et ce n'est pas de la configuration durable : d'ou
#: l'environnement plutot que le fichier TOML, dont le schema ferme reste
#: intact. Voir `docs/design/g2-sortie-preuve-transport.md` §5.2.
EVIDENCE_DIR_ENV_VAR: Final = "BOILERACK_G2_EVIDENCE_DIR"

#: Les quatre tables du schema, et aucune autre.
_TABLES: Final = ("mqtt", "vclient", "read_surface", "transaction_surface")

#: Les quatorze cles publiques, par table.
_MQTT_KEYS: Final = ("host", "port", "client_id", "keepalive", "username", "tls")
_VCLIENT_KEYS: Final = ("executable", "host", "port", "read_timeout_s")
_READ_SURFACE_KEYS: Final = ("prefix", "snapshot_period_s", "heartbeat_period_s")
_TRANSACTION_SURFACE_KEYS: Final = ("enabled",)

#: Cles refusees NOMMEMENT dans `[mqtt]`, avec leur motif. Un message dedie vaut
#: mieux qu'un « cle inconnue » generique : celui qui les ecrit a une intention
#: precise et merite d'apprendre pourquoi elle est refusee.
_MQTT_REFUSALS: Final = {
    "password": (
        f"le mot de passe ne se met jamais dans un fichier ; utilisez la "
        f"variable d'environnement {PASSWORD_ENV_VAR}"
    ),
    "command_topic": "hors surface utilisateur : cette cle n'est pas configurable",
    "ack_topic_prefix": "hors surface utilisateur : cette cle n'est pas configurable",
}

#: Valeur entiere signifiant « battement desactive ». TOML n'a pas de valeur
#: nulle ; il faut donc une convention, et celle-ci est sans ambiguite : zero
#: seconde n'a aucune interpretation utile comme periode.
_HEARTBEAT_DISABLED: Final = 0


class ConfigurationError(Exception):
    """Faute de l'utilisateur dans sa configuration, jamais une panne.

    Une seule categorie, sans hierarchie : le point d'entree est son unique
    consommateur, et il n'a qu'une decision a prendre — presenter un message
    lisible et rendre le code d'usage.

    Elle est levee par ce module uniquement, et ne doit jamais etre employee
    pour envelopper une exception survenue APRES le demarrage du runtime.
    """


# ---------------------------------------------------------------------------
# Verificateurs de type — types TOML, pas types Python
# ---------------------------------------------------------------------------


def _where(table: str, key: str) -> str:
    return f"[{table}].{key}"


def _require_str(table: str, key: str, value: Any) -> str:
    if type(value) is not str:
        raise ConfigurationError(
            f"{_where(table, key)} doit etre une chaine, pas {type(value).__name__}"
        )
    return value


def _require_int(table: str, key: str, value: Any) -> int:
    """Refuse le booleen : `isinstance(True, int)` vaut `True` en Python."""
    if type(value) is not int:
        raise ConfigurationError(
            f"{_where(table, key)} doit etre un entier, pas {type(value).__name__}"
        )
    return value


def _require_bool(table: str, key: str, value: Any) -> bool:
    if type(value) is not bool:
        raise ConfigurationError(
            f"{_where(table, key)} doit etre un booleen, pas {type(value).__name__}"
        )
    return value


def _require_number(table: str, key: str, value: Any) -> float:
    """Accepte un entier ou un flottant TOML, refuse le booleen.

    Ecrire `10` pour une duree ronde est naturel ; TOML distingue les deux types
    a la lecture, donc la tolerance ne cree aucune ambiguite.
    """
    if type(value) is int or type(value) is float:
        return float(value)
    raise ConfigurationError(
        f"{_where(table, key)} doit etre un nombre, pas {type(value).__name__}"
    )


# ---------------------------------------------------------------------------
# Lecture du fichier et controle du schema
# ---------------------------------------------------------------------------


def _read_toml(path: Path) -> Mapping[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        raise ConfigurationError(f"fichier introuvable : {path}") from None
    except IsADirectoryError:
        raise ConfigurationError(f"n'est pas un fichier : {path}") from None
    except PermissionError:
        raise ConfigurationError(f"fichier illisible : {path}") from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigurationError(f"TOML invalide dans {path} : {error}") from None
    except OSError as error:
        raise ConfigurationError(f"lecture impossible de {path} : {error}") from None


def _table(document: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    """Rend la table demandee, ou une table vide si elle est absente."""
    value = document.get(name, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"[{name}] doit etre une table")
    return value


def _check_tables(document: Mapping[str, Any]) -> None:
    unknown = sorted(set(document) - set(_TABLES))
    if unknown:
        raise ConfigurationError(
            f"table inconnue : {', '.join('[' + n + ']' for n in unknown)}"
        )


def _check_keys(table: str, content: Mapping[str, Any], known: tuple[str, ...]) -> None:
    for key in sorted(content):
        why = _MQTT_REFUSALS.get(key) if table == "mqtt" else None
        if why is not None:
            raise ConfigurationError(f"{_where(table, key)} est interdit : {why}")
        if key not in known:
            raise ConfigurationError(f"cle inconnue : {_where(table, key)}")


def _require_present(table: str, content: Mapping[str, Any], key: str) -> None:
    if key not in content:
        raise ConfigurationError(f"{_where(table, key)} est obligatoire")


# ---------------------------------------------------------------------------
# Construction des structures existantes
# ---------------------------------------------------------------------------


#: Le type rendu par la fabrique passee a `_build`. Sans lui, la fonction
#: rendrait `Any`, et chaque appelant declarant un type concret le dissimulerait.
_T = TypeVar("_T")


def _build(
    table: str, factory: Callable[..., _T], arguments: dict[str, Any]
) -> _T:
    """Delegue la validation des valeurs aux structures existantes.

    Leurs `__post_init__` restent **seules autorites** des plages, des chaines
    non vides et du format de prefixe : les revalider ici dupliquerait des
    regles et les ferait diverger. Seul le contexte de table est ajoute ; le
    message d'origine nomme deja le champ fautif.
    """
    try:
        return factory(**arguments)
    except ValueError as error:
        raise ConfigurationError(f"[{table}] : {error}") from None


def _read_evidence_dir() -> str | None:
    """Lit l'interrupteur de campagne `G.2`, une seule fois.

    Absent : `None`, et aucun puits de preuve ne sera construit — c'est le cas
    de TOUTE exploitation ordinaire. Present : sa valeur, telle quelle, sans
    interpretation. L'existence du repertoire n'est pas verifiee ici : ce module
    ne fait AUCUNE entree-sortie d'infrastructure, et une verification y
    echouerait pour de mauvaises raisons.

    Une valeur vide vaut ABSENCE : un interrupteur vide n'active rien.
    """
    value = os.environ.get(EVIDENCE_DIR_ENV_VAR)
    return value or None


def _read_secret() -> str | None:
    """Lit la variable d'environnement du SECRET, une seule fois.

    Absente : aucun mot de passe. Presente : sa valeur, telle quelle, sans
    interpretation ni decodage. Elle n'est ni journalisee, ni incluse dans un
    message : le masquage de `MqttConfig.__repr__` reste la seule representation
    possible du champ.
    """
    return os.environ.get(PASSWORD_ENV_VAR)


def _mqtt(content: Mapping[str, Any]) -> MqttConfig:
    _check_keys("mqtt", content, _MQTT_KEYS)
    _require_present("mqtt", content, "host")

    arguments: dict[str, Any] = {"host": _require_str("mqtt", "host", content["host"])}
    # Seules les cles PRESENTES sont transmises : les absentes laissent jouer le
    # defaut de la structure, qui reste l'unique endroit ou il est ecrit.
    if "port" in content:
        arguments["port"] = _require_int("mqtt", "port", content["port"])
    if "client_id" in content:
        arguments["client_id"] = _require_str("mqtt", "client_id", content["client_id"])
    if "keepalive" in content:
        arguments["keepalive"] = _require_int("mqtt", "keepalive", content["keepalive"])
    if "username" in content:
        arguments["username"] = _require_str("mqtt", "username", content["username"])
    if "tls" in content:
        arguments["tls"] = _require_bool("mqtt", "tls", content["tls"])
    arguments["password"] = _read_secret()

    return _build("mqtt", MqttConfig, arguments)


def _vclient(content: Mapping[str, Any]) -> VclientConfig:
    _check_keys("vclient", content, _VCLIENT_KEYS)
    _require_present("vclient", content, "executable")

    arguments: dict[str, Any] = {
        "executable": _require_str("vclient", "executable", content["executable"])
    }
    if "host" in content:
        arguments["host"] = _require_str("vclient", "host", content["host"])
    if "port" in content:
        arguments["port"] = _require_int("vclient", "port", content["port"])
    if "read_timeout_s" in content:
        arguments["read_timeout_s"] = _require_number(
            "vclient", "read_timeout_s", content["read_timeout_s"]
        )

    return _build("vclient", VclientConfig, arguments)


def _read_surface(content: Mapping[str, Any]) -> ReadSurfaceConfig:
    _check_keys("read_surface", content, _READ_SURFACE_KEYS)

    arguments: dict[str, Any] = {}
    if "prefix" in content:
        arguments["prefix"] = _require_str("read_surface", "prefix", content["prefix"])
    if "snapshot_period_s" in content:
        arguments["snapshot_period_s"] = _require_int(
            "read_surface", "snapshot_period_s", content["snapshot_period_s"]
        )
    if "heartbeat_period_s" in content:
        # ORDRE IMPERATIF : le type d'abord, la valeur ensuite. Comparer a zero
        # avant de verifier le type accepterait `false`, puisque `False == 0`,
        # et desactiverait le battement sans que l'utilisateur l'ait demande.
        period = _require_int(
            "read_surface", "heartbeat_period_s", content["heartbeat_period_s"]
        )
        arguments["heartbeat_period_s"] = (
            None if period == _HEARTBEAT_DISABLED else period
        )

    try:
        return ReadSurfaceConfig(**arguments)
    except ValueError as error:
        raise ConfigurationError(f"[read_surface] : {error}") from None


# ---------------------------------------------------------------------------
# Point d'entree du module
# ---------------------------------------------------------------------------


def _transaction_surface(content: Mapping[str, Any]) -> TransactionSurfaceConfig:
    """Autorite d'activation (W4-E1 §7.2, §14). FERMEE par defaut.

    Trois absences valent fermeture, et aucune ne produit d'erreur : table
    absente, table vide, cle absente. Un fichier ecrit avant ce lot reste donc
    valide, et reste ferme.

    Aucune coercition : `_require_bool` refuse `"true"`, `1` et `0` comme il
    refuse le reste. Une autorite d'ecriture ne s'accorde pas par inadvertance
    de typage.
    """
    _check_keys("transaction_surface", content, _TRANSACTION_SURFACE_KEYS)

    arguments: dict[str, Any] = {}
    if "enabled" in content:
        arguments["enabled"] = _require_bool(
            "transaction_surface", "enabled", content["enabled"]
        )
    return _build("transaction_surface", TransactionSurfaceConfig, arguments)


def load_config(path: str | os.PathLike[str]) -> RuntimeConfig:
    """Lit, valide et assemble la configuration. Ne lance jamais le runtime.

    Sequence, entierement anterieure a tout demarrage :

        lecture du fichier -> tables connues -> cles connues -> types exacts
        -> cles obligatoires -> valeurs (structures existantes) -> secret
        -> RuntimeConfig -> borne dynamique de la surface de lecture

    Toute faute rencontree leve `ConfigurationError`, en nommant la table et la
    cle. Aucune autre exception n'est prevue ; celles des structures existantes
    sont enveloppees la ou la cle concernee est connue.
    """
    path = Path(path)
    document = _read_toml(path)
    _check_tables(document)

    config = RuntimeConfig(
        mqtt=_mqtt(_table(document, "mqtt")),
        vclient=_vclient(_table(document, "vclient")),
        read_surface=_read_surface(_table(document, "read_surface")),
        transaction_surface=_transaction_surface(
            _table(document, "transaction_surface")
        ),
        evidence_dir=_read_evidence_dir(),
    )
    _check_surface(config)
    return config


def _check_surface(config: RuntimeConfig) -> None:
    """Borne dynamique de §7.4, AVANT toute construction de runtime.

    La regle n'est pas recopiee ici : elle est demandee a
    `check_snapshot_period`, la meme autorite que celle appliquee par le
    publieur. Sans cela, une valeur hors borne ne serait refusee qu'a la
    construction du runtime, sous forme de panne, alors que c'est une faute de
    saisie.
    """
    try:
        check_snapshot_period(config.specs, config.read_surface.snapshot_period_s)
    except ValueError as error:
        raise ConfigurationError(
            f"{_where('read_surface', 'snapshot_period_s')} : {error}"
        ) from None
