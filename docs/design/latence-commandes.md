# Latence des commandes — étude et recommandation

> Étude du 2026-12-26, à comportement **inchangé**. Suite du point `R2` de
> [`w2-transaction-concurrency-lifecycle.md`](w2-transaction-concurrency-lifecycle.md) §32.3.
> Niveau de preuve : **simulation**, calée sur des durées relevées sur le terrain. Aucune
> distribution n'a encore été mesurée sur le terrain.

## 1. D'où vient l'attente

Une commande reçue est déposée, puis traitée par la boucle principale, qui

1. ne se réveille **que** lorsqu'une lecture, un instantané ou un battement est dû ;
2. exécute d'abord les lectures dues, chacune prenant environ 2,2 à 4,3 s
   ([`lot2b-regime-permanent.md`](lot2b-regime-permanent.md) §3.2) ;
3. traite **au plus une** commande par passage (`W2` §13.1) ;
4. écrit (≈ 2,1 s), puis relit (≈ 2,2 s ou plus).

Il y a donc trois attentes distinctes : le **réveil** (1), la **liaison occupée** (2) et la
**file** (3 et 4). Un réveil à l'arrivée ne supprimerait que la première.

## 2. Méthode

Les vrais composants (`ReadSurfacePublisher`, `ReadSurfaceRunner`, `TransactionalCore`) sur
horloge virtuelle, avec une lecture de 2,2 s ou 3,2 s (dispersion de −5 à +30 %), une écriture de
2,1 s, une expiration et une attente de 15 s — valeurs du consommateur de référence — et des
arrivées réparties au hasard. 24 heures simulées par ligne, soit environ 600 envois.
« Réveil » modélise une boucle réveillée par l'arrivée d'une commande ; ce n'est pas du code
du dépôt.

## 3. Résultats

**Commande isolée** (lecture de 2,2 s, puis de 3,2 s) :

| Réglage | `accepted` médian / 95 % | verdict médian / 95 % / max | expirées | verdict après 15 s |
|---|---|---|---|---|
| actuel (30 s) | 2,6 / 8,7 s — 2,7 / 8,1 s | 7,2 / 13,3 / 18,1 s — 8,4 / 14,0 / 19,8 s | 0 — 0 | 1,6 % — 2,8 % |
| `heartbeat_period_s = 5` | 2,0 / 5,1 s — 2,4 / 6,0 s | 6,6 / 9,8 / 11,8 s — 8,1 / 11,8 / 14,1 s | 0 — 0 | 0 — 0 |
| `heartbeat_period_s = 2` | 1,4 / 3,3 s — 1,7 / 4,7 s | 6,0 / 8,0 / 9,7 s — 7,5 / 10,5 / 13,0 s | 0 — 0 | 0 — 0 |
| réveil à l'arrivée | 0,1 / 2,3 s — 1,0 / 3,5 s | 4,9 / 7,0 / 9,1 s — 6,7 / 9,3 / 13,8 s | 0 — 0 | 0 — 0 |

**Commandes envoyées ensemble**, part expirée (lecture de 2,2 s — 3,2 s) :

| | 2 commandes | 3 commandes | 4 commandes |
|---|---|---|---|
| actuel (30 s) | 9 % — 28 % | 39 % — 52 % | 54 % — 64 % |
| `heartbeat_period_s = 5` | 3 % — 25 % | 30 % — 49 % | 46 % — 61 % |
| réveil à l'arrivée | 1 % — 17 % | 30 % — 45 % | 48 % — 57 % |

Avec une expiration de 60 s, aucune des quatre commandes n'expire, mais le dernier verdict
arrive jusqu'à 53 s après l'envoi.

**Contrôle avec des lectures instantanées** : l'attente du réveil atteint alors 27 s, valeur
observée sur le premier banc de la PR 112. **Elle ne représente pas une chaudière réelle** : les lectures, en
prenant chacune plusieurs secondes, étalent d'elles-mêmes les échéances. Cette mesure ne doit donc
pas être présentée comme la latence attendue sur site.

**Rapprochement avec le terrain** : `accepted` 1,0 s (`W4-T`), 4,6 s (`W4-T1`) et 4,3 s (`W4-T2`) après la commande ;
verdict 3,4 à 4,2 s après `accepted`. Compatible avec le modèle ; quelques échantillons ne le valident pas.

## 4. Lecture

- Pour une commande isolée, l'existant suffit presque toujours. Le défaut résiduel n'est pas
  une commande perdue, mais un verdict arrivé juste après la fin d'une attente de 15 s : le
  consommateur conclut « timeout » alors que la valeur est appliquée.
- Pour des commandes simultanées, le coût dominant est la liaison Optolink, sérialisée.
  **Ni un battement rapide, ni un réveil à l'arrivée n'y remédient.**
- L'expiration n'est pas un défaut : elle empêche Boilerack d'entreprendre une écriture tardive.
  Elle ne rattrape pas une écriture déjà confiée à `vcontrold` ([interface MQTT](../mqtt.md#verdicts)).

Le consommateur de référence attend la fin d'un script de courbe avant de lancer le suivant.
Des envois simultanés restent possibles entre ses domaines (eau chaude, consigne, courbe), par
exemple au retour de `systeme_stable`. Les commandes de courbe ne sont pas retentées.

## 5. Options

| | Gain | Coût, risque |
|---|---|---|
| **1. `heartbeat_period_s = 5`** | supprime les verdicts tardifs d'une commande isolée dans la simulation | configuration seule ; un message MQTT toutes les 5 s ; aucune lecture de plus |
| **2. Le consommateur envoie une commande, attend le verdict, puis envoie la suivante** | seule réponse efficace aux rafales | côté consommateur |
| **3. Le consommateur allonge l'expiration (60 s) et l'attente (80 s)** | plus d'expiration jusqu'à 4 commandes | l'automatisation conclut plus tard ; une commande peut être écrite jusqu'à 60 s après la décision |
| **4. Réveil à l'arrivée (`R2`)** | ≈ 2 s de médiane, 6 s au 95ᵉ centile ; rien sur les rafales | réveil depuis le fil réseau de Paho vers la boucle ; interaction avec le descripteur des signaux (C9) ; amendement de `W2` §13, §17 |
| **5. Plusieurs commandes par passage** | vide la file sans lectures intercalées | rompt `W2` §13.1 ; retarde lectures et présence ; plusieurs `accepted` sans verdict à l'arrêt |
| **6. Priorité aux commandes entre deux lectures d'un même cycle** | réduit l'attente au 95ᵉ centile | rompt l'ordre `W2` §13.3 et l'atomicité du cycle (C7) |

## 6. Recommandation

1. **Ne pas modifier l'ordonnanceur dans la 0.1.0.** Le bénéfice mesuré du réveil est réel, mais
   modeste, et ne traite pas le seul cas où des commandes sont perdues. Il toucherait au
   code le mieux éprouvé du projet juste avant sa première publication.
2. **Régler `heartbeat_period_s = 5`** dès que les commandes sont ouvertes. Le faire après la
   qualification de la version, pour ne changer qu'une chose à la fois. Le défaut livré reste 30 s.
3. **Documenter la sérialisation** : envoyer une commande après le verdict de la précédente. Le
   paquet Home Assistant fourni le fait déjà (`mode: queued`).
4. **Côté Arsenal, sans urgence et hors de ce chantier** : porter l'attente au-delà de
   l'expiration, à 35 s par exemple pour 15 s d'expiration, afin de ne plus conclure « timeout »
   pour une commande appliquée. C'est l'écart déjà noté au contrat d'Arsenal (30 s / 20 s contre
   15 s / 15 s).
5. **Rouvrir `R2` sur mesure seulement** : si, avec un battement à 5 s, le terrain montre un 95ᵉ
   centile de `accepted` supérieur à 8 s pour des commandes isolées, ou un usage interactif qui
   l'exige.
