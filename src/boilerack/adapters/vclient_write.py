"""Adaptateur `vclient` d'ECRITURE (lot W4-B).

Complete `VClientCliReader` : le lecteur n'expose que `read` et ne satisfait donc
pas `VClient`, qui exige les deux. `VClientCli`, ici, ajoute `write` et devient
le seul type du depot a satisfaire ce Protocol.

POURQUOI CE MODULE ET PAS `vclient_cli.py`
    Le lecteur est un composant audite et stable, dont la docstring explique en
    detail pourquoi il n'ecrit pas. L'ecriture est un ajout d'un autre lot, fonde
    sur d'autres faits — la campagne terrain W4-C. Les separer garde chaque
    raisonnement lisible et laisse le lecteur intact.

DEUX PARTIES DE NATURE DIFFERENTE — W4-A §8.1
    A. **Mecanique de transport** — validation du nom, budget, lancement,
       capture, decodage, classification, absence de retry. Ne depend pas du
       terrain : c'est `VClientCli`.
    B. **Fabrication de l'invocation** — ligne d'arguments et representation
       textuelle de la valeur. Depend du terrain : c'est `WriteInvocation`, un
       collaborateur INJECTE, substituable par un double.

    W4-A §8.1 exigeait que B ne soit pas « resolue en production **avant
    W4-C** », et l'obligation 20 de §18 interdisait de livrer une fabrique
    resolue « **avant W4-C** ». **W4-C a eu lieu** : ces deux conditions sont
    echues, et `VclientWriteInvocation` est la resolution que la campagne
    autorise. B reste neanmoins injectee, sans valeur par defaut — livrer une
    piece n'est pas la brancher.

CE QUE CET ADAPTATEUR NE FAIT PAS
    Il ne decide jamais qu'une valeur a ete APPLIQUEE. W4-A §6 : succes local
    n'est pas ecriture appliquee. La confirmation est une relecture, et elle
    appartient au coeur (C3). Cet adaptateur ne relit rien, ne reessaie rien, ne
    valide aucune borne metier, ne connait ni MQTT ni profil.

Ce module ne contacte aucun systeme reel : il delegue au `ProcessRunner` qu'on
lui injecte, comme le lecteur.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, replace
from typing import Any, Final, Protocol, runtime_checkable

from boilerack.adapters.config import VclientConfig
from boilerack.adapters.process_runner import ProcessResult, ProcessRunner
from boilerack.adapters.vclient_cli import VClientCliReader
from boilerack.clock import Clock
from boilerack.decimal_form import format_scalar
from boilerack.transport.vclient import (
    EvidenceSink,
    TransportStatus,
    WriteObservation,
    WriteResult,
)

logger = logging.getLogger(__name__)

__all__ = [
    "Invocation",
    "UnrenderableValue",
    "VClientCli",
    "VclientWriteInvocation",
    "WriteInvocation",
]


#: Jeton EXACT observe dans le champ `raw` d'une ecriture acceptee, lors de la
#: campagne W4-C du 22 aout 2026 (`w4c-write-capture-protocol.md` §16.3). W4-A
#: §9.3 borne la levee de `OK` a cette chaine et a elle seule : « `raw` portant
#: une AUTRE chaine — quelle qu'elle soit, et quelque "positive" qu'elle
#: paraisse — n'est PAS cette signature ».
_RAW_SUCCESS: Final = "OK"

#: Longueur maximale d'un extrait de diagnostic place dans `detail`. W4-A §17
#: autorise un extrait BORNE, jamais la sortie entiere.
_EXCERPT_MAX: Final = 200


class UnrenderableValue(ValueError):
    """La valeur ne possede aucune representation textuelle caracterisee.

    Levee par la partie B, jamais propagee hors de `write()` : l'adaptateur la
    convertit en issue de transport, conformement a W4-A §7.2 qui interdit de
    lever pour une issue de transport.
    """


@dataclass(frozen=True)
class Invocation:
    """Ce que la partie B remet a la partie A.

    - `args` : la ligne d'arguments complete, deja construite, sans shell ;
    - `echo` : la chaine que la reponse est censee renvoyer dans son champ
      `command`. La partie A ne peut pas la deduire : elle ne connait pas la
      forme du fil, qui appartient a B. B la declare donc explicitement plutot
      que A ne la devine.

    `echo` vide signifie « je ne declare aucun echo » : la verification est alors
    omise, sans etre remplacee par une supposition.
    """

    args: list[str]
    echo: str = ""


@runtime_checkable
class WriteInvocation(Protocol):
    """Partie B de W4-A §8.1 — fabrication de l'invocation d'ecriture.

    Rend une `Invocation` complete, sans shell ni concatenation. Leve
    `UnrenderableValue` si la valeur n'a pas de forme textuelle caracterisee :
    inventer une forme reviendrait a repondre a l'inconnue I-8, que W4-C n'a pas
    levee.
    """

    def build(self, command: str, value: float) -> Invocation:
        ...


class VclientWriteInvocation:
    """Fabrique RESOLUE, telle que la campagne W4-C l'a caracterisee.

    Forme observee le 22 aout 2026, et la seule :

        <executable> [-h <host>] [-p <port>] -J -c "<commande> <valeur>"

    L'argument de `-c` porte la commande ET sa valeur, en un seul mot du shell —
    c'est ce que `03-ecriture-json.meta` a consigne, et c'est aussi ce que le
    champ `command` de la reponse renvoie en echo.

    Hote, port et executable viennent de `VclientConfig`, comme pour la lecture.
    Aucune constante de site n'est ecrite ici.
    """

    def __init__(self, config: VclientConfig) -> None:
        self._config = config

    def build(self, command: str, value: float) -> Invocation:
        self._reject_inner_space(command)
        argument = f"{command} {self.render(value)}"
        # Ordre repris de la ligne REELLEMENT executee le 22 aout 2026, consignee
        # dans `03-ecriture-json.meta` : `-J` precede `-h` et `-p`. Le lecteur
        # place `-J` en dernier ; les deux ordres sont equivalents pour un
        # analyseur d'options, mais seul celui-ci a ete observe en ECRITURE, et
        # c'est le seul motif de ce choix.
        args = [self._config.executable, "-J"]
        if self._config.host is not None:
            args += ["-h", self._config.host]
        if self._config.port is not None:
            args += ["-p", str(self._config.port)]
        args += ["-c", argument]
        # L'echo attendu est l'argument de `-c` lui-meme : c'est ce que W4-C a
        # observe dans le champ `command` de la reponse.
        return Invocation(args=args, echo=argument)

    @staticmethod
    def _reject_inner_space(command: str) -> None:
        """Refuse un nom porteur d'espacement INTERNE — garde propre a l'ecriture.

        Le lecteur autorise les espaces internes, et il le peut : son `-c` porte
        le nom SEUL, si bien qu'un nom fantaisiste ne produit qu'une commande
        inconnue. Ici, `-c` porte `"<commande> <valeur>"` : un espace interne y
        insere un mot supplementaire, et `setNiveauM1 99` avec la valeur `2`
        emettrait `setNiveauM1 99 2`.

        La reponse serait probablement rejetee — mais l'emission fautive aurait
        deja eu lieu, et c'est precisement ce qu'il faut empecher.

        Cette garde COMPLETE la validation heritee, elle ne la reecrit pas :
        `VClientCliReader._validate_command` reste inchange, les besoins de
        l'ecriture n'ayant pas a elargir les regles de la lecture.
        """
        if any(char.isspace() for char in command):
            raise UnrenderableValue(
                "un nom de commande porteur d'espacement interne inserait un mot "
                f"supplementaire dans l'argument de -c : {command!r}"
            )

    @staticmethod
    def render(value: float) -> str:
        """Rend la valeur : forme ENTIERE si elle est entiere, DECIMALE sinon.

        FORME ENTIERE — inchangee depuis W4-B
            `setNiveauM1 2` est la seule ecriture que W4-C ait observee, sur un
            datapoint `int` a pas 1. Le rendu entier n'est pas touche : les trois
            roles a conversion identite continuent de recevoir `16`, jamais
            `16.0`.

        FORME DECIMALE — I-8 levee pour le domaine de `setNeigungM1`
            L'inconnue I-8 portait sur deux choses : la forme textuelle, et la
            NORMALISATION de la valeur par le demon. Les deux sont instruites,
            sur pieces, sans terrain :

            - la definition du demon donne, pour l'unite du datapoint de pente,
              `calc set="V*10"` vers un `short` : le demon attend une valeur
              DECIMALE et applique lui-meme le facteur ;
            - il la parse par `atof`, donc avec le point pour separateur ;
            - le pont historique emet cette meme forme en production ;
            - sur les 34 crans admissibles du domaine, `atof(texte) * 10` tombe
              EXACTEMENT sur l'entier attendu : troncature et arrondi coincident,
              et la normalisation du demon est donc sans ambiguite. Un test le
              verifie cran par cran, plutot que de l'affirmer ici.

            La forme est produite par `format_scalar`, du module neutre
            `boilerack.decimal_form`, que la surface de lecture emploie deja :
            positionnel, separateur `.`, sans exposant ni zeros superflus,
            DETERMINISTE et insensible a la locale — ce que W4-A §15 exige, et
            que ce module ne reimplemente donc pas.

        CE QUI DEMEURE REFUSE, a l'identique
            booleen, non-numerique, non-fini. `UnrenderableValue` est levee
            plutot qu'un format devine : refuser est un fait, inventer serait une
            hypothese.

        RESERVE
            Aucune ecriture reelle n'a encore confirme la forme decimale en vol.
            La premiere emission demeurera une PREMIERE au sens de W4-C.
        """
        # `bool` est une sous-classe de `int` : l'ecarter explicitement evite que
        # `True` ne se rende silencieusement en `"1"`.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise UnrenderableValue(
                f"valeur non numerique ({type(value).__name__}) : {value!r}"
            )
        quantity = float(value)
        if not math.isfinite(quantity):
            raise UnrenderableValue(f"valeur non finie : {value!r}")
        if not quantity.is_integer():
            return format_scalar(quantity).decode("ascii")
        return str(int(quantity))


class VClientCli(VClientCliReader):
    """Adaptateur `vclient` COMPLET : lecture heritee, ecriture ajoutee.

    Seul type du depot a satisfaire le Protocol `VClient`. Il herite du lecteur
    plutot que de le dupliquer : W4-A §8 exige que le nom de commande soit valide
    « selon les memes regles que `VClientCliReader._validate_command` », et
    heriter rend cette identite litterale au lieu de la recopier.

    LIVRER N'EST PAS BRANCHER
        Aucun module de production ne construit cette classe. La voie
        transactionnelle reste fermee parce que rien ne la compose — et non plus
        parce qu'une dependance manquerait. C'est W4-E qui composera, pas W4-B.
    """

    def __init__(
        self,
        config: VclientConfig,
        runner: ProcessRunner,
        *,
        invocation: WriteInvocation,
        clock: Clock,
        evidence: EvidenceSink | None = None,
    ) -> None:
        """`clock` sert UNIQUEMENT a mesurer la duree d'une invocation d'ecriture.

        Elle est INJECTEE, comme tout le reste : aucun appel direct a un compteur
        de la bibliotheque standard n'est fait ici, et `VirtualClock` rend la
        mesure deterministe en test. Le chemin de LECTURE, herite de
        `VClientCliReader`, ne l'emploie pas.
        """
        super().__init__(config, runner)
        self._invocation = invocation
        self._clock = clock
        self._evidence = evidence

    # -- Ecriture ------------------------------------------------------------

    def write(self, command: str, value: float) -> WriteResult:
        """Execute AU PLUS UNE invocation d'ecriture, et classe son issue.

        Ne leve jamais pour une issue de transport (W4-A §7.2) : toute cause est
        portee par `WriteResult.status`. Seul un nom de commande invalide leve
        `InvalidCommandName`, avant toute invocation de processus, exactement
        comme `read()`.

        Aucun reessai, sous aucune forme (W4-A §13) : un echec est une issue, pas
        une invitation a recommencer.
        """
        self._validate_command(command)
        try:
            invocation = self._invocation.build(command, value)
        except UnrenderableValue as exc:
            # Aucun processus n'a ete lance. Le repli est celui de la ligne 1 de
            # W4-A §9 — meme raisonnement que `launch_failed` : rien ne prouve la
            # non-emission au sens de la taxonomie active, donc on reste prudent
            # et le coeur tranchera par relecture.
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=f"invocation non fabricable ({self._truncate(str(exc))})",
            )
        except (TypeError, ValueError) as exc:
            # Une entree que la fabrique n'a pas su qualifier — type inattendu,
            # conversion refusee. La frontiere reste ETROITE : seules ces deux
            # familles sont absorbees, et pas `Exception`. Une erreur de
            # programmation dans une fabrique substituee doit remonter, pas se
            # deguiser en issue de transport.
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=(
                    f"invocation non fabricable ({type(exc).__name__}: "
                    f"{self._truncate(str(exc))})"
                ),
            )

        # MESURE — autour de la SEULE invocation, et de rien d'autre. Le budget
        # de temps n'est pas touche : `write_timeout_s` garde sa valeur et son
        # effet, et la mesure ne l'influence en aucune facon.
        started_at = self._clock.monotonic()
        result = self._runner.run(
            invocation.args, timeout=self._config.write_timeout_s
        )
        span = self._clock.monotonic() - started_at

        # La classification est calculee D'ABORD, sans connaitre l'observation,
        # puis l'observation lui est attachee. La table fermee de W4-A §9 ne voit
        # jamais ce champ, et aucun verdict n'en depend.
        verdict = self._classify_write(invocation.echo, result)
        observation = WriteObservation(
            args=tuple(invocation.args),
            stdout=result.stdout,
            stderr=result.stderr,
            returncode=result.returncode,
            duration_s=span,
        )
        self._record_evidence(observation)
        return replace(verdict, observation=observation)

    def _record_evidence(self, observation: WriteObservation) -> None:
        """Remet l'observation au puits de preuve, s'il y en a un.

        INERTE PAR DEFAUT — `g2-sortie-preuve-transport.md` §5.1, clause 1.
        Sans puits, il n'y a pas d'appel : la branche n'est meme pas prise.

        AUCUN EFFET SUR LE VERDICT — clause 3. Le puits PEUT lever ; l'exception
        est interceptee ici et journalisee BORNEE, `type(exc).__name__` et rien
        de plus, ce que W4-A §17 autorise. La classification a deja eu lieu, et
        le `WriteResult` rendu est le meme avec ou sans puits.

        `Exception` est interceptee LARGEMENT, et c'est delibere : une preuve
        manquante est un fait a constater, jamais une cause de verdict. Sortir
        d'ici par une levee ferait dependre une issue de transport de la sante
        d'un systeme de fichiers.

        LA DUREE N'EN DEPEND PAS : `duration_s` est mesuree autour de la seule
        invocation, et le depot a lieu apres.
        """
        if self._evidence is None:
            return
        try:
            self._evidence.record(observation)
        except Exception as exc:  # noqa: BLE001 - motif ci-dessus
            logger.warning("puits de preuve en echec exc=%s", type(exc).__name__)

    # -- Classification -------------------------------------------------------

    def _classify_write(self, expected_echo: str, result: ProcessResult) -> WriteResult:
        """Table FERMEE de W4-A §9, augmentee de la seule levee de §9.3.

        Ordre du plus certain au plus incertain, repris du chemin de lecture.
        Deux statuts n'apparaissent nulle part et c'est deliberé :
        `DAEMON_UNREACHABLE` (§11.6) et `UNKNOWN_COMMAND` (§12.3) restent
        interdits — aucune signature d'echec d'ecriture n'a jamais ete observee,
        et une absence d'echec n'est pas la connaissance d'une signature d'echec.
        """
        # 1. Echec de lancement local : aucune commande n'a atteint le demon.
        if result.launch_failed:
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=f"lancement impossible ({result.launch_error or 'cause inconnue'})",
            )

        # 2. Budget epuise. W4-A §10.1 : n'affirme RIEN sur l'emission.
        if result.timed_out:
            return WriteResult(
                status=TransportStatus.TIMEOUT, detail="budget de temps epuise"
            )

        # 3. Decodage STRICT et separe, sans substitution silencieuse.
        try:
            stdout = result.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return WriteResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                detail="stdout non decodable en UTF-8",
            )
        try:
            stderr_text = result.stderr.decode("utf-8")
        except UnicodeDecodeError:
            stderr_text = "<stderr non decodable>"

        # 4. Structure. Un echo qui ne correspond pas est une sortie
        #    inexploitable, pas un echec typé : on ne saurait pas de quelle
        #    invocation elle parle.
        thing, failure = self._extract_write_object(expected_echo, stdout)
        if failure is not None:
            return WriteResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                detail=self._diagnostic(failure, stdout, stderr_text),
            )
        assert thing is not None

        # 5. LA signature de succes, litteralement (W4-A §9.3). Quatre conditions
        #    conjointes, et rien d'autre.
        #
        #    `value` n'en fait PAS partie, alors meme que §9.3 le mentionne comme
        #    observe : la clause qui suit sa mention interdit d'en « deriver quoi
        #    que ce soit ». Le consulter — fut-ce pour exiger `0.0` — serait en
        #    deriver quelque chose. Il est donc ignore, sciemment.
        if (
            result.returncode == 0
            and result.stderr == b""
            and thing["error"] == ""
            and thing["raw"] == _RAW_SUCCESS
        ):
            return WriteResult(
                status=TransportStatus.OK,
                detail="signature de succes local caracterisee par W4-C",
            )

        # 6. Tout le reste (W4-A §9, ligne 5), y compris un code retour nul.
        #    Un `error` non vide n'est pas classe : la seule erreur structuree
        #    caracterisee l'a ete en LECTURE, et §12.3 interdit de la transposer.
        return WriteResult(
            status=TransportStatus.TRANSPORT_ERROR,
            detail=self._diagnostic(
                f"signature non caracterisee (rc={result.returncode}, "
                f"raw={self._truncate(repr(thing['raw']))}, "
                f"error={self._truncate(repr(thing['error']))})",
                stdout,
                stderr_text,
            ),
        )

    # -- Extraction structuree -------------------------------------------------

    @staticmethod
    def _extract_write_object(
        expected_echo: str, stdout: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Rend l'objet utile, ou la raison pour laquelle la sortie est inexploitable.

        Meme exigence de structure que le chemin de lecture : une liste d'un seul
        objet, les quatre clefs presentes, `command` et `error` textuels.

        UNE DIFFERENCE, ETABLIE PAR W4-C
            En lecture, `command` renvoie le nom seul. En ECRITURE, il renvoie la
            commande ET son argument — `"setNiveauM1 2"`. L'echo attendu est donc
            l'invocation complete, pas le nom.
        """
        try:
            body = json.loads(stdout)
        except (json.JSONDecodeError, ValueError):
            return None, "JSON invalide"

        if not isinstance(body, list):
            return None, f"racine JSON non liste ({type(body).__name__})"
        if len(body) == 0:
            return None, "liste JSON vide"
        if len(body) > 1:
            return None, f"reponse ambigue : {len(body)} objets pour une ecriture unique"

        thing = body[0]
        if not isinstance(thing, dict):
            return None, f"element JSON non objet ({type(thing).__name__})"

        missing_files = [c for c in ("command", "value", "raw", "error") if c not in thing]
        if missing_files:
            return None, f"champs manquants : {', '.join(missing_files)}"

        if not isinstance(thing["command"], str):
            return None, "champ command non textuel"
        if expected_echo and thing["command"] != expected_echo:
            return None, (
                f"echo inattendu : {thing['command']!r} au lieu de {expected_echo!r}"
            )
        if not isinstance(thing["error"], str):
            return None, "champ error non textuel"

        # `value` doit etre NUMERIQUE. Ce n'est pas une lecture de sa grandeur :
        # la signature caracterisee porte un nombre, et une chaine, `None`, une
        # liste ou un objet a cette place decrivent une reponse d'une autre forme
        # que celle qui a ete observee. `bool` est ecarte explicitement, etant
        # une sous-classe de `int`.
        #
        # La grandeur, elle, reste ignoree — voir la classification.
        value = thing["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, f"champ value non numerique ({type(value).__name__})"

        return thing, None

    # -- Diagnostic -------------------------------------------------------------

    @staticmethod
    def _diagnostic(message: str, stdout: str, stderr: str) -> str:
        """Assemble un diagnostic BORNE dans `detail`.

        ARBITRAGE DE W4-A §7.3, OBLIGATION 11 — CONSERVE, PUIS ROUVERT.

        L'arbitrage de W4-B, tel qu'il a ete rendu, et qui reste consigne parce
        qu'il etait juste au moment ou il l'a ete :

            « `detail` suffit, et aucun champ n'est ajoute. Le seul besoin qui
            exigeait la sortie INTEGRALE d'une ecriture etait la capture de
            W4-C — or W4-C a eu lieu, et l'a capturee hors du code, dans des
            fichiers dedies. Ce qui reste utile a l'execution est un diagnostic,
            et un diagnostic se borne. Ajouter un champ a la taxonomie de
            transport pour un besoin desormais satisfait ailleurs serait un
            elargissement sans consommateur — et l'obligation 21 interdit par
            ailleurs a W4-B de modifier la taxonomie. »

        ROUVERT par `g2-observabilite-preuve.md`, et voici la cause : `G.2` fait
        de BOILERACK l'executant de l'invocation. La capture « hors du code »
        devient impossible, et le consommateur existe — `G.2` §16, item 4. Les
        deux premisses de l'arbitrage sont tombees ; W4-B ne pouvait pas les
        prevoir.

        CE QUI N'A PAS CHANGE, ET C'EST L'ESSENTIEL
            « Ce qui reste utile a l'execution est un diagnostic, et un
            diagnostic se borne. » Cette phrase reste vraie. `detail` demeure
            BORNE, par `_truncate`, et ce n'est pas par lui que passe la sortie
            integrale.

            La taxonomie `TransportStatus` n'est pas touchee non plus :
            l'obligation 21 est respectee. Le champ ajoute est
            `WriteResult.observation`, optionnel, et il ne porte aucun statut.

        OU SE TROUVE DESORMAIS LA SORTIE INTEGRALE
            Dans `WriteObservation`, rendue par `write()`. Jamais journalisee,
            jamais retenue, jamais publiee. Voir sa docstring.
        """
        pieces = [message]
        excerpt_out = stdout.strip()
        if excerpt_out:
            pieces.append(f"stdout: {VClientCli._truncate(excerpt_out)}")
        excerpt_err = stderr.strip()
        if excerpt_err:
            pieces.append(f"stderr: {VClientCli._truncate(excerpt_err)}")
        return " | ".join(pieces)

    @staticmethod
    def _truncate(fragment: str) -> str:
        """Tronque un fragment de diagnostic a la borne contractuelle.

        UNE SEULE politique de bornage, appliquee a TOUT fragment de provenance
        externe : les flux, mais aussi `raw` et `error`, qui viennent du demon et
        peuvent etre arbitrairement longs. Les borner separement puis les
        composer dans un message est ce qui rend `detail` reellement borne, et
        non seulement borne par endroits.
        """
        if len(fragment) <= _EXCERPT_MAX:
            return fragment
        return fragment[:_EXCERPT_MAX] + "…"
