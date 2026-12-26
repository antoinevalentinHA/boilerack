# Releasing

Nothing is published automatically by a merge. A release takes two deliberate human
actions: pushing a tag, then publishing the draft it creates.

## Versions

[Semantic versioning](https://semver.org). Until 1.0, an incompatible change to the
[public interface](mqtt.md#stability) increases the minor version. The version is written in
one place, `src/boilerack/__init__.py`.

A version number says nothing about hardware compatibility: that is the role of
[Evidence](evidence.md).

## Once, before the first release

On <https://pypi.org/manage/account/publishing/>, declare a *pending publisher*: project
`boilerack`, owner `antoinevalentinHA`, repository `boilerack`, workflow `release.yml`,
environment `pypi`. In the GitHub repository, create the environment `pypi` and add a
required reviewer. No token is stored anywhere. Do this **before** setting the variable
below: GitHub would otherwise create the environment without a reviewer. A pending publisher
does not reserve the name on PyPI.

In the repository settings, also enable *Private vulnerability reporting*, which
[`SECURITY.md`](../SECURITY.md) relies on, and create the label `hardware`, which the hardware
report uses.

To release on GitHub only, leave the environment uncreated and set the repository variable
`PUBLISH_TO_PYPI` to anything but `true`; that is also what happens by default.

## Each release

1. Set the date in [`CHANGELOG.md`](../CHANGELOG.md) and check the version.
2. Before the first release: update the *Install* section of the README and of the German
   page, which say that no release exists. The workflow refuses to build otherwise.
3. If the change touches reading, writing, MQTT or the service, run it on the reference boiler
   first, readings only, then commands, and note the date in the changelog.
4. Merge, then tag the merge commit:

   ```sh
   git tag -a v0.1.0 -m "Boilerack 0.1.0"
   git push origin v0.1.0
   ```

5. The workflow checks that the tag matches the version and is on `main`, runs the tests, builds the
   archives, installs the wheel and creates a **draft** release.
6. Read the draft and publish it. If `PUBLISH_TO_PYPI` is `true`, the same archives are then
   sent to PyPI, after approval by the reviewer.

A version published on PyPI can never be replaced. Mistakes are fixed by a new version.
