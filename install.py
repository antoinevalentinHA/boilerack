"""Installateur Boilerack (lots C13-B1, C13-B2 et C13-B3-b).

Implemente `docs/design/c13-installation-contract.md` : le noyau de surete
— preconditions, classification de racine, refus avant tout effet — et les
effets contractes de l'installation et de la desinstallation.

POURQUOI CE FICHIER EST A LA RACINE DU DEPOT
    Sur la cible, il s'execute AVANT que le venv existe (contrat §21) : depuis un
    checkout nu, `src/boilerack/` n'est pas importable sans manipuler
    `sys.path`. A la racine, il se lance par `python install.py`, sans artifice.
    Il reste ainsi hors du paquet, donc hors de la wheel — `[tool.hatch.build]`
    ne prend que `src/boilerack` — et hors du graphe d'import du runtime, ce qui
    rend la propriete P14 STRUCTURELLE plutot que surveillee.

BIBLIOTHEQUE STANDARD UNIQUEMENT
    Contrainte du contrat §21, et elle n'est pas esthetique : sur la cible,
    aucune dependance n'est installable avant que ce module ait fini son travail.

AUCUN `systemctl`, DANS AUCUN MODE
    `subprocess` est importe pour une seule raison : lancer le `pip` DU VENV que
    l'installateur vient de creer. Aucune autre commande n'est lancee. Les
    commandes systemd sont des DONNEES restituees a l'humain, jamais executees.
    Contrat §13.

COUTURES
    DEUX COLLABORATEURS injectables — `build_venv` et `apply_acts` —,
    plus quelques PREDICATS ET VALEURS substituables qui servent uniquement a
    eprouver des refus : `_default_system_root`, `_is_writable`,
    `_is_real_admin`, `_resolve_nologin_shell`, `_identity_exists`, et
    la version de Python passee a `installer`. Les deux premiers remplacent un
    travail ; les autres ne repondent qu'a une question. Sans eux, la suite ne
    pourrait ni s'executer hors ligne, ni eprouver le mode reel sans creer
    d'utilisateur sur la machine de developpement. Aucun n'a de hierarchie, de
    registre ni de strategie.

`main` REND UN ENTIER
    Comme la CLI du runtime, dont ce module reprend la grille de codes sans
    importer la moindre logique metier. Nuances identiques et assumees :
    l'analyseur d'arguments leve `SystemExit` pour une option invalide (`2`) et
    pour `--help` (`0`) ; et une panne SURVENUE APRES les preconditions n'est pas
    traduite — elle remonte avec sa trace, et Python en fait un `1`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import venv as _venv_stdlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final, Sequence

__all__ = [
    "HUMAN_STEPS_UNINSTALL",
    "HUMAN_STEPS_INSTALL",
    "COMMAND_PATH",
    "CONFIG_PATH",
    "ETC_PATH",
    "ENABLE_LINK_PATH",
    "OPT_PATH",
    "UNIT_DIR_PATH",
    "SECRET_PATH",
    "UNIT_PATH",
    "VENV_PATH",
    "CODE_FAILURE",
    "CODE_REFUSED",
    "CODE_SUCCESS",
    "REQUIRED_CHECKOUT_FILES",
    "GROUP",
    "METADATA_GROUP_A",
    "METADATA_GROUP_B",
    "ENVIRONMENT_TEMPLATE",
    "MINIMUM_PYTHON",
    "DIRECTORIES_OUTSIDE_VENV",
    "SHELL_UNRESOLVED",
    "CONFIG_SOURCE",
    "UNIT_SOURCE",
    "VENV_STEP_UMASK",
    "USER",
    "SystemAct",
    "Root",
    "PreconditionRefused",
    "Outcome",
    "build_parser",
    "classify_root",
    "build_venv_real",
    "uninstall",
    "entry_exists",
    "install",
    "main",
]

_PROG: Final = "install.py"

#: Grille reprise de la CLI du runtime (contrat §16), pas reinventee.
CODE_SUCCESS: Final = 0
CODE_FAILURE: Final = 1
CODE_REFUSED: Final = 2

#: PC3. Le contrat parle de l'interpreteur qui creera le venv : c'est celui qui
#: execute ce module.
MINIMUM_PYTHON: Final = (3, 11)

#: PC4, liste FERMEE. Le contrat en nomme trois, ni plus ni moins ; en exiger
#: davantage serait durcir une precondition contractee.
REQUIRED_CHECKOUT_FILES: Final = (
    "pyproject.toml",
    "systemd/boilerack.service",
    "docs/boilerack.example.toml",
)

#: Sources de copie dans le checkout (contrat §8.4).
UNIT_SOURCE: Final = "systemd/boilerack.service"
CONFIG_SOURCE: Final = "docs/boilerack.example.toml"

#: Emplacements du contrat §7, RELATIFS a la racine. Les chemins absolus de C12
#: sont obtenus en prenant la racine `/`.
OPT_PATH: Final = "opt/boilerack"
VENV_PATH: Final = "opt/boilerack/venv"
COMMAND_PATH: Final = "opt/boilerack/venv/bin/boilerack"
ETC_PATH: Final = "etc/boilerack"
CONFIG_PATH: Final = "etc/boilerack/boilerack.toml"
SECRET_PATH: Final = "etc/boilerack/boilerack.env"
UNIT_DIR_PATH: Final = "etc/systemd/system"
UNIT_PATH: Final = "etc/systemd/system/boilerack.service"

#: Contrat §8.3 etape 3. Le venv n'y figure pas : il est cree a l'etape 8.
DIRECTORIES_OUTSIDE_VENV: Final = (OPT_PATH, ETC_PATH, UNIT_DIR_PATH)

#: Identite dediee et non privilegiee (C12 §4.2, contrat §8.2).
USER: Final = "boilerack"
GROUP: Final = "boilerack"

#: Contrat §7.3, groupe A : pose AVANT l'etape venv.
METADATA_GROUP_A: Final = (
    (OPT_PATH, "root:root", "0755"),
    (ETC_PATH, "root:boilerack", "0750"),
    (CONFIG_PATH, "root:boilerack", "0640"),
    (SECRET_PATH, "root:boilerack", "0640"),
    (UNIT_PATH, "root:root", "0644"),
)

#: Contrat §7.3, groupe B : pose APRES la creation reussie du venv.
#:
#: C12 §4.1 exprime le besoin en toutes lettres — « lecture pour tous » et
#: « executable » — sous une colonne qu'il intitule « Mode indicatif ». C13 §7.2
#: en fixe la traduction numerique : `0755` pour les deux, propriete `root`. Le
#: GROUP reste volontairement non fixe, C12 ne nommant que `root` ici.
METADATA_GROUP_B: Final = (
    (VENV_PATH, "root", "0755"),
    (COMMAND_PATH, "root", "0755"),
)

#: Contrat §8.3ter. Fixe pour la SEULE duree de l'etape venv, puis restaure.
VENV_STEP_UMASK: Final = 0o022

#: Valeur portee par l'acte `utilisateur` lorsque aucune resolution n'a eu lieu,
#: c'est-a-dire en mode synthetique, ou PC8 n'est pas evaluee.
SHELL_UNRESOLVED: Final = "non resolu"

#: Actes humains restants, contrat §8.2 et §13.1. `daemon-reload` est PREMIER :
#: l'unite fraichement deposee doit etre relue avant toute activation.
HUMAN_STEPS_INSTALL: Final = (
    "systemctl daemon-reload",
    "systemctl enable boilerack.service",
    "systemctl start boilerack.service",
)
HUMAN_STEPS_UNINSTALL: Final = ("systemctl daemon-reload",)

#: Contrat §12.3. Relatif a la racine, comme tous les emplacements de §7.
ENABLE_LINK_PATH: Final = (
    "etc/systemd/system/multi-user.target.wants/boilerack.service"
)

#: Commande humaine a indiquer lorsque la garde de §12.3 refuse.
_DISABLE_COMMAND: Final = "systemctl disable --now boilerack.service"

#: Modele du fichier d'environnement, INLINE et non versionne (contrat §10.1,
#: clause 6). Il ne definit AUCUNE variable : la seule ligne qui nomme le secret
#: est un commentaire, sans valeur. Contrat §10.1, clauses 2, 3 et 4.
ENVIRONMENT_TEMPLATE: Final = """\
# Environnement d'exploitation Boilerack.
#
# Ce fichier est ATTENDU par l'unite systemd : son absence empeche le
# demarrage (voir docs/design/c12-service-contract.md, §6).
#
# Il ne definit AUCUNE variable par defaut, et son CONTENU n'est JAMAIS
# ecrase par une reinstallation.
#
# Si le broker MQTT exige un mot de passe, decommentez la ligne suivante et
# renseignez-la. Sinon, laissez-la telle quelle : la variable est
# optionnelle, c'est le fichier qui est obligatoire.
#
# BOILERACK_MQTT_PASSWORD=
"""


class PreconditionRefused(Exception):
    """Precondition non remplie : refus AVANT TOUT EFFET.

    Une seule categorie, sans hierarchie : l'appelant n'a qu'une decision a
    prendre — presenter un message nomme et rendre `CODE_REFUSED`. Elle ne doit
    jamais envelopper une panne survenue APRES le debut des effets ; une telle
    panne remonte telle quelle et devient un `1`.
    """


@dataclass(frozen=True)
class SystemAct:
    """Acte privilegie, execute en mode reel et DECLARE en mode synthetique.

    Trois champs, aucune hierarchie, aucun executant embarque : le contrat §8.2
    demande que ces actes soient « observables, inspectables, non executes », pas
    qu'ils sachent s'appliquer eux-memes.
    """

    kind: str
    target: str
    value: str


@dataclass(frozen=True)
class Root:
    """Root classee, telle que la contracte §8.1bis.

    `fournie` est ce que l'operateur a ecrit ; `resolue` est ce qui a ete
    resolu ; `is_system_root` est le resultat de la comparaison d'IDENTITE
    de repertoire — jamais d'une comparaison de chaines.
    """

    given: Path
    resolved: Path
    is_system_root: bool


@dataclass(frozen=True)
class Outcome:
    """Issue d'une operation. Les deux listes du contrat §8.2 y sont restituees."""

    code: int
    root: Root
    system_acts: tuple[SystemAct, ...]
    human_steps: tuple[str, ...]
    messages: tuple[str, ...]


# ---------------------------------------------------------------------------
# Primitives de systeme de fichiers
# ---------------------------------------------------------------------------


def entry_exists(path: Path | str) -> bool:
    """Vrai si une entree existe a ce chemin, LIEN SYMBOLIQUE PENDANT COMPRIS.

    `Path.exists()` suit le lien et rend `False` sur un lien pendant. La garde
    du contrat §12.3 laisserait alors passer exactement le cas qu'elle doit
    arreter : un lien d'activation dont la cible a deja disparu reste une entree
    que systemd lira au prochain amorcage.
    """
    return os.path.lexists(path)


def _default_system_root() -> Path:
    """Root du systeme de fichiers de la machine courante.

    COUTURE PRIVEE : les tests peuvent substituer une racine de reference pour
    prouver la classification sans jamais toucher a la vraie. Elle n'est
    accessible par AUCUNE option de ligne de commande, AUCUNE variable
    d'environnement et AUCUNE cle de configuration — voir `build_parser`.
    """
    return Path(os.sep)


def classify_root(root: Path | str, system_root: Path | None = None) -> Root:
    """Classe une racine selon le contrat §8.1bis.

    Resolution d'abord — composantes `.` et `..` eliminees, liens symboliques
    traverses —, puis comparaison d'IDENTITE du repertoire designe. Une
    comparaison de chaines classerait « synthetiques » des representations qui
    designent pourtant la racine du systeme, et rouvrirait le defaut que cette
    clause ferme.

    Une racine INEXISTANTE ne designe pas la racine du systeme : celle-ci existe
    toujours. Ce n'est pas un repli silencieux mais la seule reponse vraie ; la
    precondition PC5 refusera ensuite cette racine pour son inexistence.
    """
    if system_root is None:
        system_root = _default_system_root()
    given = Path(root)
    resolved = given.resolve()
    try:
        is_system = os.path.samefile(resolved, system_root)
    except OSError:
        is_system = False
    return Root(given=given, resolved=resolved, is_system_root=is_system)


# ---------------------------------------------------------------------------
# Preconditions — contrat §5, evaluees AVANT TOUT EFFET
# ---------------------------------------------------------------------------


def _check_python_version(version: tuple[int, ...] | None = None) -> None:
    """PC3.

    `version` est injectable UNIQUEMENT pour que la suite puisse exercer le refus
    depuis un interpreteur qui, par construction, satisfait deja la borne.
    **Cela ne prouve rien d'une execution reelle sous un interpreteur ancien** —
    le contrat conserve cette inconnue en §5, et rien ici ne la leve.
    """
    current_version = tuple(sys.version_info[:2]) if version is None else tuple(version[:2])
    if current_version < MINIMUM_PYTHON:
        expected_version = ".".join(str(n) for n in MINIMUM_PYTHON)
        found_version = ".".join(str(n) for n in current_version)
        raise PreconditionRefused(
            f"PC3 : Python {expected_version} ou superieur est requis, trouve {found_version}"
        )


def _check_combination(root: Root, acts_allowed: bool) -> None:
    """PC2. Deux combinaisons admises, toutes les autres refusees."""
    if root.is_system_root and not acts_allowed:
        raise PreconditionRefused(
            "PC2 : la racine designe la racine du systeme ; les actes systeme "
            "doivent alors etre explicitement autorises (--allow-system-acts)"
        )
    if not root.is_system_root and acts_allowed:
        raise PreconditionRefused(
            "PC2 : la racine ne designe pas la racine du systeme ; les actes "
            "systeme ne peuvent pas etre autorises sur une racine synthetique"
        )


def _check_checkout(checkout: Path) -> None:
    """PC4. Les trois fichiers du contrat, ni plus ni moins."""
    if not checkout.is_dir():
        raise PreconditionRefused(f"PC4 : checkout introuvable : {checkout}")
    missing_files = [
        name for name in REQUIRED_CHECKOUT_FILES if not (checkout / name).is_file()
    ]
    if missing_files:
        raise PreconditionRefused(
            f"PC4 : checkout incomplet, fichier(s) absent(s) : {', '.join(missing_files)}"
        )


def _is_writable(path: Path) -> bool:
    """Couture minimale : les tests substituent ce predicat.

    `os.access` ne rend pas un verdict fiable sous Windows, ou les droits ne se
    modelisent pas comme un bit d'ecriture POSIX. Fabriquer un repertoire
    reellement non inscriptible pour eprouver PC5 serait donc soit impossible,
    soit une simulation deguisee. Substituer ce PREDICAT expose exactement ce que
    le test veut eprouver — le refus et son absence d'effet — sans pretendre
    reproduire une permission POSIX.
    """
    return os.access(path, os.W_OK)


def _check_usable_root(root: Root) -> None:
    """PC5. La racine designee existe et est inscriptible."""
    if not root.resolved.is_dir():
        raise PreconditionRefused(f"PC5 : racine introuvable : {root.resolved}")
    if not _is_writable(root.resolved):
        raise PreconditionRefused(f"PC5 : racine non inscriptible : {root.resolved}")


def _is_real_admin() -> bool:
    """Couture minimale : les tests substituent ce predicat.

    Le contrat §5 retient `euid == 0` parce qu'il est deterministe et
    verifiable ; modeliser les capacites, un LSM ou `sudo` serait inverifiable
    hors terrain. `os.geteuid` n'existe pas hors POSIX : ailleurs, le mode reel
    n'a pas de sens et le predicat est faux.
    """
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def _check_privileges() -> None:
    """PC6. Mode reel seulement, evaluee AVANT TOUT EFFET."""
    if not _is_real_admin():
        raise PreconditionRefused(
            "PC6 : privileges d'administration requis en mode reel "
            "(euid 0 sur POSIX)"
        )


#: Repertoires ou `nologin` reside habituellement sans figurer dans le `PATH`
#: d'un processus non interactif. Ce sont des INDICES DE RECHERCHE, jamais une
#: autorite : ce qui compte est le resultat de la resolution, et son absence
#: fait refuser. Le contrat n'inscrit aucun chemin absolu comme norme.
_SHELL_SEARCH_HINTS: Final = ("/usr/sbin", "/sbin")


def _resolve_nologin_shell() -> str | None:
    """PC8. Resout l'executable rendant le compte non connectable.

    Strategie, volontairement la plus petite possible : chercher `nologin` dans
    le `PATH`, puis, a defaut, dans le `PATH` complete des deux repertoires
    d'indices ci-dessus. Aucune liste de distributions, aucun chemin absolu
    retenu d'avance : si rien n'est trouve, la precondition refuse.
    """
    found = shutil.which("nologin")
    if found is not None:
        return found
    path = os.pathsep.join(
        [os.environ.get("PATH", ""), *_SHELL_SEARCH_HINTS]
    )
    return shutil.which("nologin", path=path)


def _check_nologin_account() -> str:
    """PC8. Mode reel seulement, evaluee AVANT TOUT EFFET.

    Rend le chemin resolu, que l'appelant transporte jusqu'a la creation du
    compte : il n'y a **qu'une seule resolution**, et aucune recherche
    divergente plus tard.
    """
    shell = _resolve_nologin_shell()
    if shell is None:
        raise PreconditionRefused(
            "PC8 : aucun executable `nologin` resolvable sur la cible ; le "
            "compte ne pourrait pas etre rendu non connectable"
        )
    return shell


def _check_destructive_target(target: Path, root: Path) -> None:
    """Garde destructive du contrat §8.3quater.

    La cible resolue doit etre un descendant **strict** de la racine resolue.
    L'egalite est exclue : aucune cible destructive contractee n'est la racine,
    et l'admettre autoriserait sa suppression.

    La resolution suit les liens symboliques, y compris ceux des composantes
    intermediaires : c'est precisement le cas que cette garde ferme, un
    `<racine>/opt/boilerack` symbolique faisant porter la suppression hors de la
    racine.
    """
    resolved = Path(target).resolve()
    if root not in resolved.parents:
        raise PreconditionRefused(
            f"suppression refusee : {resolved} n'est pas sous la racine {root}"
        )


# ---------------------------------------------------------------------------
# Coutures : construction du venv, application des actes systeme
# ---------------------------------------------------------------------------


def build_venv_real(venv: Path, checkout: Path) -> None:
    """Cree le venv puis y installe Boilerack depuis le checkout.

    **CETTE ETAPE N'EST PAS HORS LIGNE.** `pip` recupere le moteur de
    construction declare — `hatchling` — et la dependance d'execution depuis un
    index si elle ne sont pas deja disponibles. Le contrat le dit en §15.2, et
    la fixture C12 avait deja mesure ce fait.

    Le seul processus lance est le `python` DU VENV que cette fonction vient de
    creer. Aucun `systemctl`, aucun `useradd`, aucune autre commande.
    """
    _venv_stdlib.create(venv, with_pip=True, clear=True)
    bin_dir = "Scripts" if os.name == "nt" else "bin"
    python = venv / bin_dir / ("python.exe" if os.name == "nt" else "python")
    subprocess.run(
        [str(python), "-m", "pip", "install", "--quiet", str(checkout)],
        check=True,
        capture_output=True,
        timeout=900,
    )


def _identity_exists(kind: str, name: str) -> bool:
    """Couture minimale : les tests substituent ce predicat.

    Le contrat §8.3bis dit « cree si absent » : constater l'absence est donc un
    acte a part entiere. `grp` et `pwd` sont POSIX ; hors POSIX le mode reel n'a
    pas de sens et la question ne se pose pas.
    """
    if kind == "group":
        import grp

        try:
            grp.getgrnam(name)
        except KeyError:
            return False
        return True
    import pwd

    try:
        pwd.getpwnam(name)
    except KeyError:
        return False
    return True


def _apply_real_acts(acts: Sequence[SystemAct], root: Path) -> None:
    """Applique les actes systeme. MODE REEL UNIQUEMENT.

    Fonction volontairement mince. Contrat §20 : le comportement d'un `useradd`
    reel, d'un `chown` reel et des modes reels appartient a la qualification
    terrain ; ce qui est eprouvable ici est la DECISION — appeler ou non, avec
    quels arguments, et propager l'echec.

    L'identite n'est creee que si elle est **absente** (§8.3bis), et une creation
    necessaire qui echoue leve : `check=True`, sans capture, pour que le
    diagnostic de la commande atteigne l'operateur. Aucun echec n'est avale.

    Le **shell** du compte est celui que PC8 a resolu, transporte par la valeur
    de l'acte : il n'y a **aucune seconde resolution**.
    """
    for act in acts:
        if act.kind == "group":
            if not _identity_exists("group", act.target):
                subprocess.run(["groupadd", "--system", act.target], check=True)
        elif act.kind == "user":
            if not _identity_exists("user", act.target):
                subprocess.run(
                    ["useradd", "--system", "--no-create-home", "--shell",
                     act.value, "--gid", GROUP, act.target],
                    check=True,
                )
        elif act.kind == "owner":
            shutil.chown(root / act.target, *_split_owner(act.value))
        elif act.kind == "mode":
            os.chmod(root / act.target, int(act.value, 8))
        else:
            raise ValueError(f"genre d'acte inconnu : {act.kind!r}")


def _split_owner(value: str) -> tuple[str, str | None]:
    """Decoupe `user` ou `user:group`."""
    if ":" in value:
        user, group = value.split(":", 1)
        return user, group
    return value, None


# ---------------------------------------------------------------------------
# Effets
# ---------------------------------------------------------------------------


def _metadata_acts(table: Sequence[tuple[str, str, str]]) -> list[SystemAct]:
    """Traduit une table de §7 en actes, proprietaire d'abord puis mode."""
    acts: list[SystemAct] = []
    for target, owner, mode in table:
        acts.append(SystemAct(kind="owner", target=target, value=owner))
        acts.append(SystemAct(kind="mode", target=target, value=mode))
    return acts


def install(
    checkout: Path | str,
    root: Path | str,
    acts_allowed: bool = False,
    system_root: Path | None = None,
    build_venv: Callable[[Path, Path], None] = build_venv_real,
    apply_acts: Callable[[Sequence[SystemAct], Path], None] | None = None,
    python_version: tuple[int, ...] | None = None,
) -> Outcome:
    """Installe Boilerack sous `racine`, dans l'ordre exact du contrat §8.3.

    Toutes les preconditions passent AVANT le moindre effet. Ensuite seulement,
    et dans cet ordre : identite, repertoires hors venv, configuration si
    absente, secret si absent, unite, metadonnees du groupe A, **venv detruit
    puis recree**, metadonnees du groupe B, restitution.

    L'etape venv est la SEULE etape destructive, et la DERNIERE : seules la pose
    des metadonnees du groupe B et la restitution la suivent, et ni l'une ni
    l'autre ne detruit quoi que ce soit.

    Aucune exception survenue apres les preconditions n'est traduite : elle
    remonte avec sa trace, et l'appelant en fait un `1` (contrat §16). Il n'y a
    ni rollback, ni transaction : le contrat n'en demande aucun, et §11.2 assume
    explicitement l'etat residuel d'un echec tardif.
    """
    # --- Preconditions : aucun effet ---------------------------------------
    classified_root = classify_root(root, system_root)
    _check_combination(classified_root, acts_allowed)
    _check_python_version(python_version)
    checkout = Path(checkout)
    _check_checkout(checkout)
    _check_usable_root(classified_root)
    shell = SHELL_UNRESOLVED
    if acts_allowed:
        _check_privileges()
        shell = _check_nologin_account()

    # --- FRONTIERE : les effets commencent ici -----------------------------
    base = classified_root.resolved
    if apply_acts is None:
        apply_acts = _apply_real_acts
    messages: list[str] = []

    # 2. Identite. En mode synthetique elle est DECLAREE, jamais creee.
    # Elle precede l'appropriation (§8.3bis) : un changement de proprietaire vers
    # `root:boilerack` echoue si le groupe n'existe pas encore. L'acte
    # `utilisateur` porte le shell resolu par PC8, ou `SHELL_UNRESOLVED` en mode
    # synthetique, ou aucune resolution n'a lieu.
    acts: list[SystemAct] = [
        SystemAct(kind="group", target=GROUP, value="cree si absent"),
        SystemAct(kind="user", target=USER, value=shell),
    ]

    # 3. Repertoires hors venv.
    for relative in DIRECTORIES_OUTSIDE_VENV:
        (base / relative).mkdir(parents=True, exist_ok=True)

    # 4 et 5. Contenus de l'exploitant : deposes SI ABSENTS SEULEMENT.
    messages.append(
        _deposit_if_absent(
            base / CONFIG_PATH, (checkout / CONFIG_SOURCE).read_bytes(), "configuration"
        )
    )
    messages.append(
        _deposit_if_absent(
            base / SECRET_PATH, ENVIRONMENT_TEMPLATE.encode("utf-8"), "environnement"
        )
    )

    # 6. Unite : TOUJOURS redeposee, copie octet pour octet du checkout.
    (base / UNIT_PATH).write_bytes((checkout / UNIT_SOURCE).read_bytes())

    # 7. Metadonnees du groupe A.
    acts.extend(_metadata_acts(METADATA_GROUP_A))
    if acts_allowed:
        apply_acts(tuple(acts), base)

    # 8. SEULE ETAPE DESTRUCTIVE : le venv est detruit puis recree.
    #
    # La garde de §8.3quater precede la suppression : une cible resolue hors de
    # la racine est refusee, et rien n'est supprime. A ce stade, les effets des
    # etapes 3 a 7 existent deja — le contrat ne borne ici que la SUPPRESSION.
    #
    # Le `umask` de §8.3ter couvre la SEULE creation du venv et l'installation du
    # paquet, et il est restaure succes ou echec : la destruction, elle, reste en
    # dehors de sa portee.
    venv = base / VENV_PATH
    _check_destructive_target(venv, base)
    if venv.exists():
        shutil.rmtree(venv)
    previous_umask = os.umask(VENV_STEP_UMASK)
    try:
        build_venv(venv, checkout)
    finally:
        os.umask(previous_umask)

    # 9. Metadonnees du groupe B, apres creation reussie du venv.
    acts_b = _metadata_acts(METADATA_GROUP_B)
    acts.extend(acts_b)
    if acts_allowed:
        apply_acts(tuple(acts_b), base)

    # 10. Restitution.
    messages.append(
        "la configuration deposee est un EXEMPLE : relisez-la avant tout demarrage"
    )
    return Outcome(
        code=CODE_SUCCESS,
        root=classified_root,
        system_acts=tuple(acts),
        human_steps=HUMAN_STEPS_INSTALL,
        messages=tuple(messages),
    )


def _deposit_if_absent(target: Path, content: bytes, what: str) -> str:
    """Ecrit `contenu` seulement si `cible` est absente. Rend un message.

    PRESERVER N'EST PAS ECHOUER (contrat §9.2) : trouver le fichier en place est
    une issue NORMALE, signalee et rendue avec un succes. Seules les METADONNEES
    sont ensuite reappliquees (contrat §9.1) ; le contenu, lui, n'est ni ecrase,
    ni fusionne, ni corrige.
    """
    if entry_exists(target):
        return f"{what} existante preservee : {target}"
    target.write_bytes(content)
    return f"{what} initiale deposee : {target}"


def uninstall(
    root: Path | str,
    acts_allowed: bool = False,
    system_root: Path | None = None,
) -> Outcome:
    """Desinstalle Boilerack. Supprime le programme, preserve l'exploitant.

    Supprime `/opt/boilerack` — venv compris — et l'unite. **Preserve**
    `/etc/boilerack/`, la configuration, le secret, l'utilisateur et le groupe :
    contrat §12.1 et §12.2, ou la troisieme raison est decisive — un GID libere
    pourrait etre reattribue et rendre le secret lisible.

    PC3 et PC4 ne sont pas evaluees : la desinstallation ne cree aucun venv et ne
    consomme aucun checkout. Les exiger durcirait des preconditions que le
    contrat rattache a l'installation.

    Idempotente : une seconde execution ne trouve rien a supprimer et reussit.
    """
    classified_root = classify_root(root, system_root)
    _check_combination(classified_root, acts_allowed)
    _check_usable_root(classified_root)

    base = classified_root.resolved
    link = base / ENABLE_LINK_PATH
    if entry_exists(link):
        raise PreconditionRefused(
            f"l'unite parait activee : {link} existe. Desactivez-la d'abord : "
            f"{_DISABLE_COMMAND}"
        )

    # Garde de §8.3quater sur les DEUX cibles supprimees ici, avant toute
    # suppression : si l'une resout hors de la racine, rien n'est supprime.
    opt = base / OPT_PATH
    unit = base / UNIT_PATH
    if opt.exists():
        _check_destructive_target(opt, base)
    if entry_exists(unit):
        _check_destructive_target(unit, base)

    # --- FRONTIERE : les effets commencent ici -----------------------------
    messages: list[str] = []
    if opt.exists():
        shutil.rmtree(opt)
        messages.append(f"programme supprime : {opt}")
    else:
        messages.append(f"rien a supprimer : {opt} est absent")

    if entry_exists(unit):
        unit.unlink()
        messages.append(f"unite supprimee : {unit}")
    else:
        messages.append(f"rien a supprimer : {unit} est absente")

    messages.append(
        f"preserves : {base / ETC_PATH}, sa configuration, son secret, "
        f"l'utilisateur et le groupe {USER}"
    )
    return Outcome(
        code=CODE_SUCCESS,
        root=classified_root,
        system_acts=(),
        human_steps=HUMAN_STEPS_UNINSTALL,
        messages=tuple(messages),
    )


# ---------------------------------------------------------------------------
# Interface en ligne de commande
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Analyseur d'arguments. Aucun effet de bord.

    `--root` est OBLIGATOIRE et SANS DEFAUT sur les deux commandes : c'est la
    traduction de PC1, et la raison en est de surete, non de style — voir
    contrat §8.1. `--allow-system-acts` est le second bouton, ferme par defaut.

    AUCUNE OPTION N'EXPOSE LA RACINE SYSTEME DE REFERENCE. La couture qui permet
    aux tests d'en substituer une est un argument nomme des fonctions internes,
    volontairement absent de cette surface.
    """
    parser = argparse.ArgumentParser(
        prog=_PROG,
        description=(
            "Installateur Boilerack. Ne demarre jamais le service et n'execute "
            "jamais systemctl."
        ),
    )
    subparsers = parser.add_subparsers(dest="cmd", required=True, metavar="COMMANDE")

    install_parser = subparsers.add_parser("install", help="installe Boilerack")
    install_parser.add_argument(
        "--checkout",
        required=True,
        metavar="CHEMIN",
        help="repertoire du checkout Boilerack (obligatoire)",
    )
    _add_common_options(install_parser)

    uninstall_parser = subparsers.add_parser("uninstall", help="desinstalle Boilerack")
    _add_common_options(uninstall_parser)

    return parser


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        required=True,
        metavar="CHEMIN",
        help=(
            "racine sous laquelle porter les effets (obligatoire ; aucune valeur "
            "par defaut, y compris vers la racine du systeme)"
        ),
    )
    parser.add_argument(
        "--allow-system-acts",
        action="store_true",
        help=(
            "autorise l'execution reelle des actes systeme privilegies ; "
            "admis uniquement lorsque la racine designe la racine du systeme"
        ),
    )


def main(
    argv: Sequence[str] | None = None,
    system_root: Path | None = None,
    build_venv: Callable[[Path, Path], None] = build_venv_real,
    apply_acts: Callable[[Sequence[SystemAct], Path], None] | None = None,
) -> int:
    """Analyse, valide, agit, rend le resultat logique. Ne quitte jamais le processus.

    `system_root`, `build_venv` et `apply_acts` sont les coutures
    privees decrites en tete de module. Aucune n'est atteignable depuis la ligne
    de commande.
    """
    arguments = build_parser().parse_args(argv)

    try:
        if arguments.cmd == "install":
            outcome = install(
                checkout=arguments.checkout,
                root=arguments.root,
                acts_allowed=arguments.allow_system_acts,
                system_root=system_root,
                build_venv=build_venv,
                apply_acts=apply_acts,
            )
        else:
            outcome = uninstall(
                root=arguments.root,
                acts_allowed=arguments.allow_system_acts,
                system_root=system_root,
            )
    except PreconditionRefused as refusal:
        # Pas de trace d'appels : la faute est dans l'invocation, une pile
        # designerait le code et n'apprendrait rien a qui tape une commande.
        print(f"{_PROG}: refus : {refusal}", file=sys.stderr)
        return CODE_REFUSED

    for message in outcome.messages:
        print(f"{_PROG}: {message}")
    if outcome.system_acts:
        label = "executes" if arguments.allow_system_acts else "declares, non executes"
        print(f"{_PROG}: actes systeme {label} :")
        for act in outcome.system_acts:
            print(f"  {act.kind} {act.target} {act.value}")
    print(f"{_PROG}: actes humains restants, a executer vous-meme :")
    for cmd in outcome.human_steps:
        print(f"  {cmd}")
    return outcome.code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
