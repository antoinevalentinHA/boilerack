"""Boilerack installer (lots C13-B1, C13-B2 and C13-B3-b).

Implements `docs/design/c13-installation-contract.md`: the safety core
(preconditions, root classification, refusal before any effect) and the
contracted effects of installing and uninstalling.

WHY THIS FILE LIVES AT THE REPOSITORY ROOT
    On the target it runs BEFORE the venv exists (contract §21): from a bare
    checkout, `src/boilerack/` cannot be imported without tampering with
    `sys.path`. At the root it is simply run as `python install.py`. It also
    stays out of the package, hence out of the wheel (`[tool.hatch.build]` only
    takes `src/boilerack`), and out of the runtime import graph, which makes
    property P14 structural rather than something to police.

STANDARD LIBRARY ONLY
    Required by contract §21: on the target, no dependency can be installed
    before this module has finished its work.

NO `systemctl`, IN ANY MODE
    `subprocess` serves two purposes: running the `pip` of the venv the installer
    has just created and, in real mode only, `groupadd` / `useradd` (contract
    §8.3bis). systemd commands are data returned to the human, never executed.
    Contract §13.

SEAMS
    Two injectable collaborators, `build_venv` and `apply_acts`, plus a few
    replaceable predicates and values that exist only to test refusals:
    `_default_system_root`, `_is_writable`, `_is_real_admin`,
    `_resolve_nologin_shell`, `_identity_exists`, and the Python version passed
    to `install`. The first two replace work; the others only answer a question.
    Without them the suite could neither run offline nor exercise real mode
    without creating a user on the development machine. There is no hierarchy,
    registry or strategy behind any of them.

`main` RETURNS AN INTEGER
    Like the runtime CLI, whose exit codes this module reuses without importing
    any business logic. The same caveats apply: the argument parser raises
    `SystemExit` for an invalid option (`2`) and for `--help` (`0`); and a
    failure occurring after the preconditions is not translated: it propagates
    with its traceback, and Python turns it into a `1`.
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

#: Exit codes shared with the runtime CLI (contract §16).
CODE_SUCCESS: Final = 0
CODE_FAILURE: Final = 1
CODE_REFUSED: Final = 2

#: PC3. The contract refers to the interpreter that will create the venv, which is
#: the one running this module.
MINIMUM_PYTHON: Final = (3, 11)

#: PC4, CLOSED list. The contract names exactly three files; requiring more would
#: tighten a contracted precondition.
REQUIRED_CHECKOUT_FILES: Final = (
    "pyproject.toml",
    "systemd/boilerack.service",
    "docs/boilerack.example.toml",
)

#: Copy sources in the checkout (contract §8.4).
UNIT_SOURCE: Final = "systemd/boilerack.service"
CONFIG_SOURCE: Final = "docs/boilerack.example.toml"

#: Locations from contract §7, RELATIVE to the root. The absolute paths of C12 are
#: obtained by taking `/` as the root.
OPT_PATH: Final = "opt/boilerack"
VENV_PATH: Final = "opt/boilerack/venv"
COMMAND_PATH: Final = "opt/boilerack/venv/bin/boilerack"
ETC_PATH: Final = "etc/boilerack"
CONFIG_PATH: Final = "etc/boilerack/boilerack.toml"
SECRET_PATH: Final = "etc/boilerack/boilerack.env"
UNIT_DIR_PATH: Final = "etc/systemd/system"
UNIT_PATH: Final = "etc/systemd/system/boilerack.service"

#: Contract §8.3 step 3. The venv is not listed: it is created at step 8.
DIRECTORIES_OUTSIDE_VENV: Final = (OPT_PATH, ETC_PATH, UNIT_DIR_PATH)

#: Dedicated, unprivileged identity (C12 §4.2, contract §8.2).
USER: Final = "boilerack"
GROUP: Final = "boilerack"

#: Contract §7.3, group A: applied BEFORE the venv step.
METADATA_GROUP_A: Final = (
    (OPT_PATH, "root:root", "0755"),
    (ETC_PATH, "root:boilerack", "0750"),
    (CONFIG_PATH, "root:boilerack", "0640"),
    (SECRET_PATH, "root:boilerack", "0640"),
    (UNIT_PATH, "root:root", "0644"),
)

#: Contract §7.3, group B: applied AFTER the venv has been created successfully.
#:
#: C12 §4.1 states the need in words ("readable by all" and "executable") under a
#: column titled "Indicative mode". C13 §7.2 fixes the numeric translation: `0755`
#: for both, owned by `root`. The group is deliberately left unset, since C12 only
#: names `root` here.
METADATA_GROUP_B: Final = (
    (VENV_PATH, "root", "0755"),
    (COMMAND_PATH, "root", "0755"),
)

#: Contract §8.3ter. Set only for the duration of the venv step, then restored.
VENV_STEP_UMASK: Final = 0o022

#: Value carried by the `user` act when no resolution took place, i.e. in synthetic
#: mode, where PC8 is not evaluated.
SHELL_UNRESOLVED: Final = "unresolved"

#: Remaining human steps, contract §8.2 and §13.1. `daemon-reload` comes FIRST: the
#: freshly deposited unit must be reread before any enablement.
HUMAN_STEPS_INSTALL: Final = (
    "systemctl daemon-reload",
    "systemctl enable boilerack.service",
    "systemctl start boilerack.service",
)
HUMAN_STEPS_UNINSTALL: Final = ("systemctl daemon-reload",)

#: Contract §12.3. Relative to the root, like every location in §7.
ENABLE_LINK_PATH: Final = (
    "etc/systemd/system/multi-user.target.wants/boilerack.service"
)

#: Command to suggest to the human when the guard of §12.3 refuses.
_DISABLE_COMMAND: Final = "systemctl disable --now boilerack.service"

#: Environment file template, INLINE and not versioned (contract §10.1, clause 6).
#: It defines NO variable: the only line naming the secret is a comment, without a
#: value. Contract §10.1, clauses 2, 3 and 4.
ENVIRONMENT_TEMPLATE: Final = """\
# Boilerack runtime environment.
#
# The systemd unit REQUIRES this file: without it, the service does not
# start (see docs/design/c12-service-contract.md, §6).
#
# It defines NO variable by default, and its CONTENT is NEVER overwritten
# by a reinstallation.
#
# If the MQTT broker requires a password, uncomment the following line and
# fill it in. Otherwise leave it as is: the variable is optional, the file
# is mandatory.
#
# BOILERACK_MQTT_PASSWORD=
"""


class PreconditionRefused(Exception):
    """Unmet precondition: refusal BEFORE ANY EFFECT.

    A single category, no hierarchy: the caller has only one decision to make,
    which is to show a named message and return `CODE_REFUSED`. It must never
    wrap a failure occurring after effects have begun; such a failure propagates
    as is and becomes a `1`.
    """


@dataclass(frozen=True)
class SystemAct:
    """Privileged act, executed in real mode and only declared in synthetic mode.

    Three fields, no hierarchy, no embedded executor: contract §8.2 requires
    these acts to be "observable, inspectable, not executed", not to know how to
    apply themselves.
    """

    kind: str
    target: str
    value: str


@dataclass(frozen=True)
class Root:
    """Classified root, as contracted by §8.1bis.

    `given` is what the operator wrote; `resolved` is what it resolved to;
    `is_system_root` is the result of comparing directory IDENTITY, never of
    comparing strings.
    """

    given: Path
    resolved: Path
    is_system_root: bool


@dataclass(frozen=True)
class Outcome:
    """Outcome of an operation. Carries both lists required by contract §8.2."""

    code: int
    root: Root
    system_acts: tuple[SystemAct, ...]
    human_steps: tuple[str, ...]
    messages: tuple[str, ...]


# ---------------------------------------------------------------------------
# Filesystem primitives
# ---------------------------------------------------------------------------


def entry_exists(path: Path | str) -> bool:
    """True if an entry exists at this path, DANGLING SYMLINKS INCLUDED.

    `Path.exists()` follows the link and returns `False` for a dangling one. The
    guard of contract §12.3 would then let through exactly the case it must stop:
    an enablement link whose target is already gone is still an entry systemd
    will read at the next boot.
    """
    return os.path.lexists(path)


def _default_system_root() -> Path:
    """Filesystem root of the current machine.

    PRIVATE SEAM: tests may substitute a reference root to prove the
    classification without ever touching the real one. No command-line option,
    environment variable or configuration key gives access to it; see
    `build_parser`.
    """
    return Path(os.sep)


def classify_root(root: Path | str, system_root: Path | None = None) -> Root:
    """Classify a root according to contract §8.1bis.

    Resolve first (`.` and `..` components eliminated, symlinks followed), then
    compare the IDENTITY of the designated directory. Comparing strings would
    classify as synthetic some spellings that do designate the system root, and
    would reopen the defect this clause closes.

    A NONEXISTENT root does not designate the system root, which always exists.
    This is not a silent fallback but the only true answer; precondition PC5 will
    then refuse that root because it does not exist.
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
# Preconditions: contract §5, evaluated BEFORE ANY EFFECT
# ---------------------------------------------------------------------------


def _check_python_version(version: tuple[int, ...] | None = None) -> None:
    """PC3.

    `version` is injectable only so that the suite can exercise the refusal from
    an interpreter that necessarily satisfies the bound already. This proves
    nothing about an actual run under an older interpreter: contract §5 keeps
    that as an unknown, and nothing here resolves it.
    """
    current_version = tuple(sys.version_info[:2]) if version is None else tuple(version[:2])
    if current_version < MINIMUM_PYTHON:
        expected_version = ".".join(str(n) for n in MINIMUM_PYTHON)
        found_version = ".".join(str(n) for n in current_version)
        raise PreconditionRefused(
            f"PC3: Python {expected_version} or later is required, found {found_version}"
        )


def _check_combination(root: Root, acts_allowed: bool) -> None:
    """PC2. Two combinations are allowed, all others are refused."""
    if root.is_system_root and not acts_allowed:
        raise PreconditionRefused(
            "PC2: the root designates the system root; system acts must then be "
            "explicitly allowed (--allow-system-acts)"
        )
    if not root.is_system_root and acts_allowed:
        raise PreconditionRefused(
            "PC2: the root does not designate the system root; system acts "
            "cannot be allowed on a synthetic root"
        )


def _check_checkout(checkout: Path) -> None:
    """PC4. The three files of the contract, no more and no less."""
    if not checkout.is_dir():
        raise PreconditionRefused(f"PC4: checkout not found: {checkout}")
    missing_files = [
        name for name in REQUIRED_CHECKOUT_FILES if not (checkout / name).is_file()
    ]
    if missing_files:
        raise PreconditionRefused(
            f"PC4: incomplete checkout, missing file(s): {', '.join(missing_files)}"
        )


def _is_writable(path: Path) -> bool:
    """Minimal seam: tests replace this predicate.

    `os.access` gives no reliable verdict on Windows, where permissions do not
    map to a POSIX write bit. Building a genuinely unwritable directory to test
    PC5 would therefore be either impossible or a simulation in disguise.
    Replacing this predicate exposes exactly what the test is about (the refusal
    and its lack of effects) without pretending to reproduce a POSIX permission.
    """
    return os.access(path, os.W_OK)


def _check_usable_root(root: Root) -> None:
    """PC5. The designated root exists and is writable."""
    if not root.resolved.is_dir():
        raise PreconditionRefused(f"PC5: root not found: {root.resolved}")
    if not _is_writable(root.resolved):
        raise PreconditionRefused(
            f"PC5: root is not writable: {root.resolved} (run as root?)"
        )


def _is_real_admin() -> bool:
    """Minimal seam: tests replace this predicate.

    Contract §5 settles on `euid == 0` because it is deterministic and
    verifiable; modelling capabilities, an LSM or `sudo` could not be verified
    off target. `os.geteuid` does not exist outside POSIX: there, real mode is
    meaningless and the predicate is false.
    """
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def _check_privileges() -> None:
    """PC6. Real mode only, evaluated BEFORE ANY EFFECT."""
    if not _is_real_admin():
        raise PreconditionRefused(
            "PC6: administrator privileges are required in real mode "
            "(euid 0 on POSIX)"
        )


#: Directories where `nologin` usually lives without being in the `PATH` of a
#: non-interactive process. These are SEARCH HINTS, never an authority: what counts
#: is the result of the resolution, and finding nothing causes a refusal. The
#: contract sets no absolute path as a norm.
_SHELL_SEARCH_HINTS: Final = ("/usr/sbin", "/sbin")


def _resolve_nologin_shell() -> str | None:
    """PC8. Resolve the executable that makes the account unable to log in.

    Deliberately the smallest possible strategy: look for `nologin` in `PATH`,
    then, failing that, in `PATH` extended with the two hint directories above.
    No list of distributions, no absolute path settled in advance: if nothing is
    found, the precondition refuses.
    """
    found = shutil.which("nologin")
    if found is not None:
        return found
    path = os.pathsep.join(
        [os.environ.get("PATH", ""), *_SHELL_SEARCH_HINTS]
    )
    return shutil.which("nologin", path=path)


def _check_nologin_account() -> str:
    """PC8. Real mode only, evaluated BEFORE ANY EFFECT.

    Returns the resolved path, which the caller carries through to account
    creation: resolution happens only once, so no later lookup can diverge.
    """
    shell = _resolve_nologin_shell()
    if shell is None:
        raise PreconditionRefused(
            "PC8: no `nologin` executable could be resolved on the target; the "
            "account could not be barred from logging in"
        )
    return shell


def _check_destructive_target(target: Path, root: Path) -> None:
    """Destructive guard of contract §8.3quater.

    The resolved target must be a STRICT descendant of the resolved root.
    Equality is excluded: no contracted destructive target is the root itself,
    and allowing it would permit deleting the root.

    Resolution follows symlinks, including those in intermediate components.
    That is precisely the case this guard closes: a symlinked
    `<root>/opt/boilerack` would make the deletion act outside the root.
    """
    resolved = Path(target).resolve()
    if root not in resolved.parents:
        raise PreconditionRefused(
            f"deletion refused: {resolved} is not under root {root}"
        )


# ---------------------------------------------------------------------------
# Seams: building the venv, applying system acts
# ---------------------------------------------------------------------------


def build_venv_real(venv: Path, checkout: Path) -> None:
    """Create the venv, then install Boilerack into it from the checkout.

    THIS STEP IS NOT OFFLINE. `pip` fetches the declared build backend
    (`hatchling`) and the runtime dependency from an index if they are not
    already available. Contract §15.2 says so, and the C12 fixture had already
    measured it.

    The only process launched is the `python` of the venv this function has just
    created. No `systemctl`, no `useradd`, no other command.
    """
    _venv_stdlib.create(venv, with_pip=True, clear=True)
    bin_dir = "Scripts" if os.name == "nt" else "bin"
    python = venv / bin_dir / ("python.exe" if os.name == "nt" else "python")
    subprocess.run(
        [str(python), "-m", "pip", "install", "--quiet", str(checkout)],
        # Output is left visible: when pip fails (no network, no space left), its message is
        # the only explanation the person at the terminal will get.
        check=True,
        timeout=900,
    )


def _identity_exists(kind: str, name: str) -> bool:
    """Minimal seam: tests replace this predicate.

    Contract §8.3bis says "created if absent", so establishing absence is a step
    in its own right. `grp` and `pwd` are POSIX; outside POSIX, real mode is
    meaningless and the question does not arise.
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
    """Apply the system acts. REAL MODE ONLY.

    Deliberately thin. Contract §20: the behaviour of a real `useradd`, a real
    `chown` and real modes belongs to field qualification; what can be tested
    here is the DECISION, i.e. whether to call, with which arguments, and
    propagating failure.

    The identity is created only if it is absent (§8.3bis), and a required
    creation that fails raises: `check=True`, without capture, so that the
    command's own diagnostics reach the operator. No failure is swallowed.

    The account's shell is the one resolved by PC8, carried by the act's value:
    there is no second resolution.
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
            raise ValueError(f"unknown act kind: {act.kind!r}")


def _split_owner(value: str) -> tuple[str, str | None]:
    """Split `user` or `user:group`."""
    if ":" in value:
        user, group = value.split(":", 1)
        return user, group
    return value, None


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------


def _metadata_acts(table: Sequence[tuple[str, str, str]]) -> list[SystemAct]:
    """Turn a §7 table into acts, owner first and then mode."""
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
    """Install Boilerack under `root`, in the exact order of contract §8.3.

    All preconditions are checked BEFORE the first effect. Only then, and in this
    order: identity, directories outside the venv, configuration if absent,
    secret if absent, unit, group A metadata, venv destroyed and recreated,
    group B metadata, report.

    The venv step is the only destructive step, and it comes last: only setting
    group B metadata and reporting follow it, and neither destroys anything.

    No exception raised after the preconditions is translated: it propagates with
    its traceback, and the caller turns it into a `1` (contract §16). There is no
    rollback and no transaction: the contract requires none, and §11.2 explicitly
    accepts the residual state left by a late failure.
    """
    # --- Preconditions: no effects -----------------------------------------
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

    # --- BOUNDARY: effects start here --------------------------------------
    base = classified_root.resolved
    if apply_acts is None:
        apply_acts = _apply_real_acts
    messages: list[str] = []

    # 2. Identity. In synthetic mode it is DECLARED, never created.
    # It precedes ownership changes (§8.3bis): changing the owner to
    # `root:boilerack` fails if the group does not exist yet. The `user` act
    # carries the shell resolved by PC8, or `SHELL_UNRESOLVED` in synthetic
    # mode, where no resolution takes place.
    acts: list[SystemAct] = [
        SystemAct(kind="group", target=GROUP, value="created if absent"),
        SystemAct(kind="user", target=USER, value=shell),
    ]

    # 3. Directories outside the venv.
    for relative in DIRECTORIES_OUTSIDE_VENV:
        (base / relative).mkdir(parents=True, exist_ok=True)

    # 4 and 5. Operator-owned contents: deposited ONLY IF ABSENT.
    messages.append(
        _deposit_if_absent(
            base / CONFIG_PATH, (checkout / CONFIG_SOURCE).read_bytes(), "configuration"
        )
    )
    messages.append(
        _deposit_if_absent(
            base / SECRET_PATH, ENVIRONMENT_TEMPLATE.encode("utf-8"), "environment file"
        )
    )

    # 6. Unit: ALWAYS redeposited, copied byte for byte from the checkout.
    (base / UNIT_PATH).write_bytes((checkout / UNIT_SOURCE).read_bytes())

    # 7. Group A metadata.
    acts.extend(_metadata_acts(METADATA_GROUP_A))
    if acts_allowed:
        apply_acts(tuple(acts), base)

    # 8. THE ONLY DESTRUCTIVE STEP: the venv is destroyed and recreated.
    #
    # The guard of §8.3quater precedes the deletion: a target resolving outside
    # the root is refused, and nothing is deleted. At this point the effects of
    # steps 3 to 7 already exist; the contract only bounds the DELETION here.
    #
    # The `umask` of §8.3ter covers only the creation of the venv and the
    # installation of the package, and is restored on success or failure. The
    # destruction itself is outside its scope.
    venv = base / VENV_PATH
    _check_destructive_target(venv, base)
    if venv.exists():
        shutil.rmtree(venv)
    previous_umask = os.umask(VENV_STEP_UMASK)
    try:
        build_venv(venv, checkout)
    finally:
        os.umask(previous_umask)

    # 9. Group B metadata, once the venv has been created successfully.
    acts_b = _metadata_acts(METADATA_GROUP_B)
    acts.extend(acts_b)
    if acts_allowed:
        apply_acts(tuple(acts_b), base)

    # 10. Report.
    messages.append(
        "the deposited configuration is an EXAMPLE: review it before starting the service"
    )
    return Outcome(
        code=CODE_SUCCESS,
        root=classified_root,
        system_acts=tuple(acts),
        human_steps=HUMAN_STEPS_INSTALL,
        messages=tuple(messages),
    )


def _deposit_if_absent(target: Path, content: bytes, what: str) -> str:
    """Write `content` only if `target` is absent. Returns a message.

    PRESERVING IS NOT FAILING (contract §9.2): finding the file already in place
    is a normal outcome, reported as such and returned as a success. Only the
    METADATA is then reapplied (contract §9.1); the content is never overwritten,
    merged or corrected.
    """
    if entry_exists(target):
        return f"existing {what} preserved: {target}"
    target.write_bytes(content)
    return f"initial {what} deposited: {target}"


def uninstall(
    root: Path | str,
    acts_allowed: bool = False,
    system_root: Path | None = None,
) -> Outcome:
    """Uninstall Boilerack. Removes the program, preserves what the operator owns.

    Removes `/opt/boilerack` (venv included) and the unit. PRESERVES
    `/etc/boilerack/`, the configuration, the secret, the user and the group:
    contract §12.1 and §12.2, whose third reason is decisive: a freed GID could
    be reassigned and make the secret readable.

    PC3 and PC4 are not evaluated: uninstalling creates no venv and consumes no
    checkout. Requiring them would tighten preconditions that the contract ties
    to installation.

    Idempotent: a second run finds nothing to remove and succeeds.
    """
    classified_root = classify_root(root, system_root)
    _check_combination(classified_root, acts_allowed)
    _check_usable_root(classified_root)

    base = classified_root.resolved
    link = base / ENABLE_LINK_PATH
    if entry_exists(link):
        raise PreconditionRefused(
            f"the unit appears to be enabled: {link} exists. Disable it first: "
            f"{_DISABLE_COMMAND}"
        )

    # Guard of §8.3quater on BOTH targets deleted here, before any deletion: if
    # either resolves outside the root, nothing is deleted.
    opt = base / OPT_PATH
    unit = base / UNIT_PATH
    if opt.exists():
        _check_destructive_target(opt, base)
    if entry_exists(unit):
        _check_destructive_target(unit, base)

    # --- BOUNDARY: effects start here --------------------------------------
    messages: list[str] = []
    if opt.exists():
        shutil.rmtree(opt)
        messages.append(f"program removed: {opt}")
    else:
        messages.append(f"nothing to remove: {opt} is absent")

    if entry_exists(unit):
        unit.unlink()
        messages.append(f"unit removed: {unit}")
    else:
        messages.append(f"nothing to remove: {unit} is absent")

    messages.append(
        f"preserved: {base / ETC_PATH}, its configuration, its secret, "
        f"the {USER} user and group"
    )
    return Outcome(
        code=CODE_SUCCESS,
        root=classified_root,
        system_acts=(),
        human_steps=HUMAN_STEPS_UNINSTALL,
        messages=tuple(messages),
    )


# ---------------------------------------------------------------------------
# Command-line interface
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Argument parser. No side effects.

    `--root` is REQUIRED and HAS NO DEFAULT on both commands: this implements
    PC1, for reasons of safety, not style; see contract §8.1.
    `--allow-system-acts` is the second switch, off by default.

    NO OPTION EXPOSES THE REFERENCE SYSTEM ROOT. The seam that lets tests
    substitute one is a named argument of the internal functions, deliberately
    absent from this interface.
    """
    parser = argparse.ArgumentParser(
        prog=_PROG,
        description=(
            "Boilerack installer. Never starts the service and never runs "
            "systemctl."
        ),
    )
    subparsers = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    install_parser = subparsers.add_parser("install", help="install Boilerack")
    install_parser.add_argument(
        "--checkout",
        required=True,
        metavar="PATH",
        help="Boilerack checkout directory (required)",
    )
    _add_common_options(install_parser)

    uninstall_parser = subparsers.add_parser("uninstall", help="uninstall Boilerack")
    _add_common_options(uninstall_parser)

    return parser


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        required=True,
        metavar="PATH",
        help=(
            "root under which effects are applied (required; there is no default, "
            "not even the system root)"
        ),
    )
    parser.add_argument(
        "--allow-system-acts",
        action="store_true",
        help=(
            "allow privileged system acts to be actually executed; "
            "only accepted when the root designates the system root"
        ),
    )


def main(
    argv: Sequence[str] | None = None,
    system_root: Path | None = None,
    build_venv: Callable[[Path, Path], None] = build_venv_real,
    apply_acts: Callable[[Sequence[SystemAct], Path], None] | None = None,
) -> int:
    """Parse, validate, act, return the logical result. Never exits the process.

    `system_root`, `build_venv` and `apply_acts` are the private seams described
    at the top of the module. None can be reached from the command line.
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
        # No traceback: the mistake is in the invocation, and a stack trace would
        # point at the code and teach nothing to someone typing a command.
        print(f"{_PROG}: refused: {refusal}", file=sys.stderr)
        return CODE_REFUSED

    for message in outcome.messages:
        print(f"{_PROG}: {message}")
    if outcome.system_acts:
        label = "executed" if arguments.allow_system_acts else "declared, not executed"
        print(f"{_PROG}: system acts {label}:")
        for act in outcome.system_acts:
            print(f"  {act.kind} {act.target} {act.value}")
    print(f"{_PROG}: remaining human steps, to run yourself:")
    for cmd in outcome.human_steps:
        print(f"  {cmd}")
    return outcome.code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
