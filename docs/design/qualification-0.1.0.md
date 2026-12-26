# Qualification terrain de la 0.1.0 — protocole

> **Statut : NON EXÉCUTÉ.** Ce document décrit ce qu'il faut faire et constater. Il ne
> prouve rien tant que le §9 n'est pas rempli.
>
> Portée : l'installation de référence, passant de la version en production
> (`main`, `6a4746f`, `__version__` `0.0.0`) à la branche de la PR 112 (`0.1.0`).
> Aucune constante de site n'est écrite ici : `<broker>`, `<id>`, `<vcontrold>` (unité du démon)
> et `<timer-guard>` (timer du superviseur) sont à remplacer.

## 1. Principe

Même configuration, même préfixe, mêmes droits : **seul le code change**. On constate
d'abord en lecture seule, puis en écriture, et on revient en arrière au premier critère
manqué. Aucune modification d'Arsenal, de `vcontrold` ou du broker.

| Phase | Durée | Écrit dans la chaudière ? | Interruption |
|---|---|---|---|
| A. État de référence | 15 min | non | aucune |
| B. Préparation | 5 min | non | aucune |
| C. Bascule, lecture seule | 20 min | **non**, commandes fermées | ≈ 1 min |
| D. Écritures supervisées | 30 min | **oui**, 4 allers-retours | ≈ 1 min |
| E. Reprise sur incident | 30 min | un aller-retour (E3) | ≈ 5 min |
| F. Observation | 7 jours | usage normal | aucune |

> **Neutraliser le superviseur pendant C, D et E.** Il sonde `vclient` et, après deux échecs,
> **redémarre la machine** ([`lot2b-regime-permanent.md` §4.4](lot2b-regime-permanent.md)).
> L'essai E2 le déclencherait. `systemctl stop <timer-guard>` avant C ;
> `systemctl start <timer-guard>` à la fin de E, **ou dès que l'on interrompt la
> qualification**. Vérifier que son service n'est pas en cours d'exécution.

Choisir un moment sans demande de chauffe, loin d'un cycle d'eau chaude et de
l'auto-ajustement de la courbe (10 h). **Être sur place** pendant D et E.

Commandes à lancer dans un shell `root` sur le Pi. Préparer :

```sh
Q=/root/qualif-0.1.0; mkdir -p "$Q"; cd "$Q"
SUB="mosquitto_sub -h <broker> -u <id> -P <mot-de-passe>"
```

Le mot de passe se trouve alors dans l'historique du shell : l'effacer ensuite
(`history -c`).

## 2. Phase A — état de référence, sur la version actuelle

```sh
systemctl is-active boilerack.service boiler_bridge.service     # active, inactive
systemctl is-enabled boilerack.service boiler_bridge.service    # enabled, disabled
systemctl show -p NRestarts,ExecMainStartTimestamp boilerack.service | tee avant.service
systemctl cat boilerack.service > avant.unite
sha256sum /etc/boilerack/* /etc/systemd/system/boilerack.service.d/* > avant.sha256
/opt/boilerack/venv/bin/python -c 'import boilerack; print(boilerack.__version__)'
timeout 600 $SUB -t 'boilerack/#' -F '%I|%r|%q|%t|%p' > avant.mqtt
```

Relever aussi les quatre consignes sur l'afficheur de la chaudière.

**Entrée en B seulement si** : Boilerack actif, `boiler_bridge` inactif, état de chaîne `ok`,
dix mesures `fresh`, aucune alerte Arsenal en cours, et quatre consignes identiques entre
l'afficheur et MQTT.

## 3. Phase B — préparation, sans toucher au service

```sh
git clone --branch claude/blissful-einstein-wtmttn \
  https://github.com/antoinevalentinHA/boilerack /root/boilerack-pr112
git -C /root/boilerack-pr112 log -1 --format=%H | tee commit
cp -a /opt/boilerack /opt/boilerack.avant
cp -a /etc/boilerack /root/qualif-0.1.0/etc-boilerack
cp -a /etc/systemd/system/boilerack.service avant.boilerack.service
```

La copie de `/opt/boilerack` **est** le retour arrière : elle ne demande ni réseau, ni
réinstallation. La copie de `/etc/boilerack` contient le mot de passe : la laisser à `root`.

Vérifier que la configuration réelle est acceptée par la nouvelle version, sans rien démarrer :

```sh
python3 -m venv /root/essai && /root/essai/bin/pip -q install /root/boilerack-pr112
/root/essai/bin/python -c '
from boilerack.config import load_config
c = load_config("/etc/boilerack/boilerack.toml")
print(c.read_surface.prefix, c.transaction_surface, c.read_surface.heartbeat_period_s)'
```

| | Critère |
|---|---|
| **B1** | la commande affiche le préfixe `boilerack` et l'état actuel des commandes, sans erreur |
| **B2** | `/opt/boilerack.avant/venv` existe ; le service n'a pas redémarré |

## 4. Phase C — bascule en lecture seule

Fermer d'abord le chemin de commande, dans `/etc/boilerack/boilerack.toml` :
`[transaction_surface] enabled = false`. Pendant cette phase, **les commandes d'Arsenal
restent sans réponse** : ses scripts concluent à un timeout. C'est attendu.

```sh
systemctl stop <timer-guard>
date -Is | tee bascule
systemctl stop boilerack.service
python3 /root/boilerack-pr112/install.py install \
  --checkout /root/boilerack-pr112 --root / --allow-system-acts | tee install.log
systemctl daemon-reload
systemctl start boilerack.service
sleep 60; systemctl status boilerack.service --no-pager
timeout 600 $SUB -t 'boilerack/#' -F '%I|%r|%q|%t|%p' > apres-lecture.mqtt
journalctl -u boilerack.service --since "$(cat bascule)" --no-pager > apres-lecture.log
```

Comparer ce qui ne dépend ni du temps, ni des valeurs :

```sh
for f in avant apres-lecture; do cut -d'|' -f4 $f.mqtt | sort -u > $f.topics; done
diff <(grep -v /ack/ avant.topics) <(grep -v /ack/ apres-lecture.topics) && echo TOPICS IDENTIQUES
for f in avant apres-lecture; do grep 'telemetry_status' $f.mqtt | tail -1 | cut -d'|' -f5 \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["chain"], sorted(d["measurements"]), sorted({tuple(sorted(v)) for v in d["measurements"].values()}))'; done
```

| | Critère d'acceptation |
|---|---|
| **C1** | `active`, `NRestarts=0`, version `0.1.0` dans le venv |
| **C2** | `sha256sum -c avant.sha256` : tout est identique, sauf `boilerack.toml`, modifié à la main ; le drop-in d'exclusion est intact |
| **C3** | `boiler_bridge.service` toujours `inactive` et `disabled` |
| **C4** | mêmes topics qu'en A ; les deux lignes de structure sont égales ; chaîne `ok`, dix mesures `fresh` en moins de 2 minutes |
| **C5** | les valeurs concordent avec l'afficheur de la chaudière |
| **C6** | dans Arsenal : pont en ligne, mesures disponibles, aucune nouvelle alerte |
| **C7** | aucun `ERROR`, aucune trace Python, aucun `read failed` durable dans `apres-lecture.log` ; aucune ligne `command path OPEN` |

**Un critère manqué : retour arrière (§8).**

## 5. Phase D — écritures supervisées

Remettre `enabled = true`, redémarrer, attendre `boiler_commandable_*` à `on` dans Arsenal.
Dans un second terminal, laisser tourner :

```sh
$SUB -t boilerack/command -t 'boilerack/ack/#' -t 'boilerack/telemetry/#' \
  -F '%I|%r|%q|%t|%p' | tee ecritures.mqtt
```

Agir **par le chemin normal d'Arsenal**, comme lors des épreuves A-5 à A-8, un rôle à la
fois, en attendant le verdict avant de continuer :

| | Rôle | Aller | Retour | Remarque |
|---|---|---|---|---|
| **D1** | `dhw_setpoint` | valeur actuelle + 1 | valeur actuelle | le garde ECS peut rétablir la valeur de lui-même ; ballon au-dessus de la nouvelle consigne |
| **D2** | `heating_setpoint` | + 1 | valeur actuelle | |
| **D3** | `heating_curve_shift` | − 1 | valeur actuelle | aucun filet : rétablir soi-même |
| **D4** | `heating_curve_slope` | − 0,1 | valeur actuelle | aucun filet : rétablir soi-même |

Critères, pour **chacune** des huit commandes :

1. `accepted`, puis `applied`, avec le `request_id` de la commande ;
2. la ligne `verdict ... status=applied` du journal porte le même identifiant ;
3. la valeur est visible sur l'afficheur **et** dans `boilerack/telemetry/...` à la lecture suivante ;
4. les acquittements ne sont pas retenus (`%r` vaut `0`) ;
5. noter le délai entre la commande et `accepted`, puis `applied` (§7).

**Un `timeout` n'est pas un feu vert pour recommencer.** `vcontrold` peut exécuter la commande
plus tard, quand la liaison se libère. Attendre deux minutes, relire l'afficheur, puis décider.

**Refus et messages malformés.** Ces cinq essais ne changent rien, même en cas de défaut :
la valeur est hors bornes, illisible, ou déjà celle de la chaudière. `<uuid>` : `cat /proc/sys/kernel/random/uuid`, une nouvelle à chaque
fois. Dates en UTC : `date -u +%FT%TZ` et `date -u -d '+60 sec' +%FT%TZ`.

```sh
PUB="mosquitto_pub -h <broker> -u <id> -P <mot-de-passe> -q 1 -t boilerack/command"
$PUB -m '{"request_id":"<uuid>","ts":"<maintenant>","expires_at":"<+60 s>","source":"qualif","role":"dhw_setpoint","value":61}'
$PUB -m '{"request_id":"<uuid>","ts":"<maintenant>","expires_at":"<passé>","source":"qualif","role":"dhw_setpoint","value":<valeur actuelle>}'
$PUB -m 'ceci n est pas du JSON'
python3 -c 'print("["*100000)' > hostile.txt; $PUB -f hostile.txt
$PUB -m '{"request_id":"<uuid>","role":"a\u0000b"}'
```

| | Critère |
|---|---|
| **D5** | hors bornes : `rejected`, `invalid_value_out_of_range`, aucune valeur modifiée |
| **D6** | expirée : `rejected`, `expired`, aucune valeur modifiée |
| **D7** | les trois messages malformés : `rejected`, `invalid_payload`, sur `ack/_unknown` |
| **D8** | après eux : même PID, aucune nouvelle ligne `MQTT disconnected`, et une commande normale (D1) est `applied`. Ce sont les deux défauts corrigés par la PR : **ne jamais faire ces essais sur l'ancienne version**, et ne jamais ajouter `-r` |
| **D9** | en fin de phase, les quatre consignes sont celles relevées en A |

**Un `applied` alors que l'afficheur montre une autre valeur est éliminatoire** : arrêter
Boilerack, rétablir la valeur à la main, puis retour arrière.

## 6. Phase E — reprise sur incident

Sans commande en cours. Entre deux essais, attendre la chaîne `ok`.

| | Geste | Critère |
|---|---|---|
| **E1** | redémarrer le broker MQTT | reconnexion en moins de 3 minutes (l'attente entre deux essais croît jusqu'à 2 minutes), `online` republié, **même PID** |
| **E2** | superviseur arrêté, vérifié ; `systemctl stop <vcontrold>`, 3 minutes, puis `start` | une ligne `read failed` par commande, puis `read recovered` ; chaîne `unavailable`, puis `ok` ; `bridge/online` reste `online` ; même PID ; Arsenal signale puis lève l'incident |
| **E3** | après E1, une commande sans effet notable (D1) | `applied` : l'abonnement aux commandes a survécu |
| **E4** | `systemctl restart boilerack.service` | `offline`, puis `online` ; arrêt en moins de 90 s, broker joignable |
| **E5** | redémarrer le Pi | Boilerack `active`, `boiler_bridge` `inactive`, chaîne `ok`, `<timer-guard>` `active` |

## 7. Mesure de latence

Arsenal arrondit ses dates à la seconde et le broker n'horodate pas : l'heure à retenir est celle
de réception, écrite par `mosquitto_sub`. Avec `ecritures.mqtt`, pour chaque commande : `t(accepted) − t(command)` et
`t(verdict) − t(command)`. Références, d'après la simulation décrite dans
[`latence-commandes.md`](latence-commandes.md) : `accepted` médian ≈ 2,6 s, 95 % sous 9 s ;
verdict médian ≈ 7 s. Ce n'est **pas** un critère d'acceptation de la version, dont
l'ordonnancement n'a pas changé : c'est la donnée qui manque pour décider de la suite.

Relever aussi, pendant la phase F, toute commande `expired` et toute attente dépassée
côté Arsenal, avec l'heure et le nombre de commandes simultanées.

## 8. Retour arrière

Si `[home_assistant]` a été ajouté à la configuration, l'ancienne version la refuse (code `2`,
sans relance). La restauration de `/etc/boilerack` ci-dessous règle ce cas.

Éprouvé hors site le 2026-12-26, dans une racine temporaire : la version rétablie est bien
l'ancienne et s'exécute. Durée attendue : moins de 2 minutes, dont au plus 90 s d'arrêt.

```sh
systemctl stop boilerack.service
mv /opt/boilerack /opt/boilerack.pr112
cp -a /opt/boilerack.avant /opt/boilerack
cp -a /root/qualif-0.1.0/etc-boilerack/. /etc/boilerack/
cp -a /root/qualif-0.1.0/avant.boilerack.service /etc/systemd/system/boilerack.service
systemctl daemon-reload
systemctl start boilerack.service
systemctl start <timer-guard>
/opt/boilerack/venv/bin/python -c 'import boilerack; print(boilerack.__version__)'   # 0.0.0
cd /root/qualif-0.1.0 && sha256sum -c avant.sha256                                    # tout OK
```

Puis vérifier : `bridge/online` à `online`, chaîne `ok`, consignes égales à celles de A.

**Second recours**, si Boilerack ne fonctionne dans aucune version :
`systemctl stop boilerack.service`, puis `systemctl start boiler_bridge.service`
([`lot2b-regime-permanent.md` §6](lot2b-regime-permanent.md)). Ses topics sont différents :
Arsenal ne le suit plus. La chaudière, elle, continue avec ses dernières consignes ; elles
restent réglables sur son afficheur.

**Déclencheurs pendant F** : redémarrage inattendu, chaîne non `ok` plus de 10 minutes
alors que `vclient` répond à la main, `applied` démenti par une lecture, ou verdict absent
pour deux commandes de suite.

Après 7 jours sans déclencheur : supprimer `/opt/boilerack.avant`,
`/root/essai` et `/root/qualif-0.1.0/etc-boilerack`.

## 9. Constat

| | Résultat | Date, pièce |
|---|---|---|
| Commit qualifié | | `commit` |
| A – état de référence | | |
| B1–B2 | | |
| C1–C7 | | |
| D1–D9 | | |
| E1–E5 | | |
| F – 7 jours | | |
| Latences relevées | | |
| **Décision** | | |

Ne porter `applied` au crédit de la version `0.1.0` dans
[`docs/evidence.md`](../evidence.md) qu'après la phase D.
