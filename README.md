## Configuration du contact SEC pour systemd

Le service API charge le contact depuis `~/.config/buffettvalue/sec.env`. Pour utiliser le fichier
protégé du workspace, lancez `scripts/install_sec_contact.sh` (ou passez-lui le chemin du fichier
comme premier argument). Le script refuse un User-Agent vide ou manifestement factice, copie le
fichier en mode `0600`, installe le drop-in systemd, sauvegarde les configurations précédentes,
recharge systemd et redémarre uniquement l’API BuffettValue. En cas d’échec, il restaure les fichiers
antérieurs et redémarre l’API avec l’ancienne configuration. Il n’active ni le runner PAPER ni aucun
ordre.

Vérifiez `systemctl --user show buffettvalue-preview-api.service -p EnvironmentFiles` sans afficher
les valeurs d’environnement, puis `GET /v1/paper/status`. L’installation et le redémarrage doivent
être réalisés avec les droits d’accès requis à `~/.config` et `~/.config/systemd/user`.

# BuffettValue — recherche et valorisation sourcée

## DCF en service

La page servie exige un CIK SEC, un UUID MKD explicitement rapproché de la même entreprise,
et des hypothèses de projection saisies sans valeur prédéfinie. Le flux de trésorerie,
la dette, les actions et le cours doivent venir des sources SEC et MKD avec provenance.
Les observations MKD staged_unverified restent visibles comme non certifiées et ne
permettent aucun ordre PAPER ou réel.

Les API de calcul manuel, MKD seul ou fichier SEC local avec cours saisi sont désactivées.

## Actualisation quotidienne de recherche

`python -m buffettvalue.daily_pipeline` lit un univers externe configuré à
`~/.config/buffettvalue/universe.json`, récupère Company Facts SEC et les
observations MKD en lecture seule, puis écrit un rapport horodaté et `latest.json`
dans `~/.local/state/buffettvalue/daily-research`. Chaque ligne exige un CIK,
ticker, symbole, MIC, dates de validité, UUID MKD, devise EUR/USD et
`identity_confirmed: true`; l'application ne déduit pas le rapprochement SEC/MKD.
Sans SEC_USER_AGENT valide, les sources ne sont pas
appelées et les exclusions restent visibles.

Le classement est descriptif: il utilise le score de résilience FCF existant et
montre le cutoff SEC, la provenance MKD, la fraîcheur calendrier et le motif de
chaque exclusion. Il ne génère ni signal ni transaction. Les unités systemd dans
`deploy/systemd/buffettvalue-daily-research@.*` sont des modèles à installer après
déploiement contrôlé; elles ne sont ni copiées ni activées par ce changement.
La politique de référence est `evidence/paper-data-policy-2026-12-08.md` dans
Trading Factory. Le mode reste `RESEARCH_ONLY`; aucune création de compte ou
écriture PAPER n'est effectuée par ce scanner.

Le scan exige le contrat MKD enrichi: identité courante explicite et, par barre,
fournisseur, révision, publication, première disponibilité, ingestion et qualité.
Il dérive les séances avec `exchange-calendars` selon le MIC et exclut une série
incomplète, une identité divergente, une révision dupliquée ou tout temps futur.
Le contrat actuellement servi peut ne pas contenir ces champs; dans ce cas la
ligne reste rejetée avec son motif et aucune donnée n'est déduite.
L’ancienne interface locale python -m buffettvalue.web et le CLI DCF manuel répondent
avec un refus; ils ne produisent aucune valorisation faute de provenance des deux sources.

## Évaluation multi-scénarios DCF

`buffettvalue.valuation.evaluate_dcf_scenarios` calcule un DCF pour chaque jeu
d'hypothèses explicitement fourni par l'appelant. Aucun taux de croissance,
actualisation, croissance terminale ou horizon n'a de valeur par défaut: un
scénario incomplet est rejeté. FCF, nombre d'actions et dette nette doivent être
fournis avec leur valeur, période, date de dépôt et accession SEC propres. Chaque
date de dépôt et période doivent respecter le cutoff SEC; ce cutoff doit précéder
la date UTC du signal. Le scanner lie ces preuves aux faits Company Facts, et
calcule le score de qualité sur la même date de coupure.

Le statut `RESEARCH_GATES_PASSED` signifie uniquement que le score est au moins
4/6 et que la marge de sécurité atteint 25 % dans chaque scénario fourni. Ces
seuils reprennent les contrôles du ledger. Le moteur ne choisit pas les scénarios;
le scanner peut émettre un candidat d'achat déterministe, toujours marqué
`paper_eligible: false` et sans autorisation réelle. Il ne calcule cette analyse
que lorsqu'une politique explicite lui est transmise;
sinon il marque le DCF exclu avec `DCF_SCENARIO_POLICY_NOT_CONFIGURED`.

evaluate reste un calculateur interne utilisé par le chemin API SEC + MKD après validation
des sources; les exemples JSON servent aux tests et ne sont pas des données d'entreprise.

Le scanner peut recevoir `--dcf-scenario-policy /path/policy.json`. Ce fichier
doit fournir `policy_id`, `max_net_debt_age_days` (entier explicite) et une liste non vide de
scénarios nommés, chacun avec `growth`, `discount`, `terminal_growth` et `years`.
Aucune hypothèse DCF ni ancienneté maximale de dette nette n'est ajoutée par
défaut. Les sorties financières ne sont calculées que pour un cours USD; les faits
SEC en USD ne sont pas comparés à un cours EUR sans taux de change sourcé. FCF et
actions doivent chacun dater d'au plus 550 jours, conformément aux limites
existantes de la recherche. Les trois montants sont accompagnés de leur accession,
date de dépôt et période; toute pièce absente, ambiguë, future ou périmée exclut
l'évaluation avec son motif. Une évaluation DCF réussie reste recherche seule et
ne rend pas la ligne admissible au PAPER.

## Import d'un fichier SEC Company Facts

Télécharger le fichier JSON officiel d'une entreprise depuis `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json` (CIK sur 10 chiffres), conformément aux conditions SEC et avec une identification User-Agent appropriée. Aucun téléchargement automatisé n'est encore implémenté.

```bash
python3 -m buffettvalue.sec_cli --input /chemin/vers/CIK##########.json --as-of 2026-06-30
```

Le rapport affiche les flux de trésorerie annuels, les investissements, le FCF calculé, les dates de dépôt SEC et le nombre d'actions publié. Les données déposées après `--as-of` sont exclues. Cette première version ne traite que les formulaires 10-K/10-K/A et les tags US-GAAP principaux ; elle ne couvre pas toutes les entreprises ni toutes les variantes XBRL. **Aucun signal d'achat ou ordre PAPER n'est autorisé sur cette seule base.**

## Collecte SEC automatique (première étape)

La SEC impose un User-Agent identifiant l'application et une adresse de contact. Le runtime BuffettValue accepte uniquement le User-Agent explicitement autorisé pour Trading Factory :

```bash
export SEC_USER_AGENT='Hermes Digital Consulting besse.niort@gmail.com'
python3 -m buffettvalue.sec_download --cik 320193 --as-of 2026-06-30
```

Le CIK 320193 correspond à Apple Inc. Le fichier est enregistré dans `data/sec/` ; aucune clé API ni source payante n'est nécessaire. La collecte est déclenchée à la demande, sans rafraîchissement intensif. **Ne pas versionner les fichiers SEC téléchargés**. L'analyse reste `RESEARCH_ONLY`, sans prix certifié ni ordre PAPER.

## Recherche historique locale

`buffettvalue.research.backtest` combine un document Company Facts fourni localement,
des observations de prix USD et des hypothèses DCF explicites. Les prix doivent être
strictement chronologiques et positifs. Pour chaque date, seuls les dépôts jusqu'à la
veille sont utilisés : la date SEC ne précise pas l'heure de disponibilité. Le score
qualité va de 0 à 6 : un point par année de FCF positif sur cinq exercices consécutifs,
et un point si le FCF du dernier exercice dépasse celui du premier. Un historique
insuffisant ou discontinu ne produit aucun score. Le bloc `resilience` décrit ces mêmes cinq exercices : moyenne, médiane, minimum et maximum du FCF en USD, nombre d’exercices à FCF nul ou négatif et plus longue séquence consécutive de tels exercices. Ces statistiques descriptives ne modifient pas le score ni le filtre ; une valeur FCF invalide rend le score indisponible (`INVALID_FCF`). Les cinq périodes doivent se suivre sans jour manquant entre deux exercices ; cette exigence s'applique aussi au FCF moyen sur cinq ans. Les périodes annuelles qui se chevauchent sont exclues lorsque les faits ne permettent pas de les départager, même si une période concurrente ne contient qu’un seul des deux faits ou contient des valeurs contradictoires ; une date de début manquante, invalide ou postérieure à la fin exclut aussi toute période connue contenant sa date de fin tant que ce fait reste non résolu ; un ancien exercice peut alors rester visible dans l’historique. Le DCF utilise le dernier FCF,
les actions publiées et la dette nette USD fournie par l'utilisateur. Pour les actions, un formulaire explicitement indiqué doit être 10-K, 10-K/A, 10-Q ou 10-Q/A. Un fait plus récent d’un autre formulaire rend les actions indéterminées jusqu’à une observation périodique ultérieure ; le score FCF reste indépendant. Les faits simplifiés sans formulaire restent acceptés sans certification.

```python
from buffettvalue.research import backtest
result = backtest(company_facts, [
    {"date": "2024-03-01", "price": 100, "currency": "USD"},
    {"date": "2025-03-01", "price": 110, "currency": "USD"},
], growth=0.03, discount=0.10, terminal_growth=0.02,
   years=10, net_debt_usd=0)
```

Par défaut, le dernier exercice et la date de référence du nombre d’actions doivent
chacun dater de 550 jours au maximum à la date du prix. Les paramètres optionnels
`max_fcf_age_days` et `max_shares_age_days` permettent de modifier ces limites
(entiers positifs ou nuls, seuil inclus). Le champ `freshness` indique les âges et
statuts `FRESH`, `STALE`, `MISSING` ou `UNRESOLVED` ; une période annuelle plus récente non résolue (faits incomplets, contradictoires ou incompatibles) supprime le score et le DCF même si un ancien FCF reste visible. Un FCF périmé supprime également le score et le DCF,
et des actions périmées suppriment le DCF. Un filtre sans score ou DCF ne prend
pas de décision. Ces contrôles ne certifient pas les données.

Le rendement relie simplement deux observations successives : il ne représente ni
une stratégie, ni dividendes, frais ou performance investissable. Les prix et la dette
ne sont pas vérifiés ; les données SEC peuvent être révisées et ne constituent pas une
archive certifiée point-in-time. Le résultat reste `research_only`,
`point_in_time_verified=False` et `paper_eligible=False`. Cette fonction n'accède à
aucun réseau ni base de données et ne convertit pas les devises.

### Évaluation historique d'un filtre de recherche

`screen_backtest` applique, à chaque observation, un seuil de qualité (entier de
0 à 6) et une marge de sécurité minimale (de 0 inclus à 1 exclu). Elle reprend
les mêmes données locales et le même décalage de publication que `backtest` :

```python
from buffettvalue.research import screen_backtest
result = screen_backtest(company_facts, prices, growth=0.03, discount=0.10,
                         terminal_growth=0.02, years=10, net_debt_usd=0,
                         min_quality=5, min_margin=0.2)
```

`screen_selected` vaut `None` quand le score ou la marge manque, sinon un
booléen. `selected_intervals` compte les observations sélectionnées ayant un
prix suivant ; `mean_next_price_return` est la moyenne simple de leurs rendements
entre prix successifs, ou `None` si aucune n'existe. Le dernier point peut être
sélectionné mais ne contribue pas à cette moyenne. Les intervalles peuvent avoir
des durées différentes ; les dividendes, frais, liquidité et biais de sélection
ne sont pas modélisés. Ce n'est ni un portefeuille ni une performance investissable.
Les hypothèses et la dette sont fixes sur tout l'historique ; leur disponibilité
historique n'est pas vérifiée. Résultat strictement réservé à la recherche.

L'option `require_filing_provenance=True` (ou `true` dans le JSON de recherche)
rend la décision indéterminée si l'un des cinq exercices du score ou le nombre
d'actions retenu comporte un fait sans numéro de dépôt. Les motifs apparaissent
dans `screen_reasons` et la même règle s'applique aux scénarios DCF. Les valeurs
et le score restent visibles pour audit. Cette vérification de présence ne
certifie ni les données, ni les prix, ni leur disponibilité historique ; elle
ne vérifie pas non plus la provenance des hypothèses ou de la dette externe.

Le filtre facultatif `max_nonpositive_fcf_streak` limite la plus longue séquence
d’exercices consécutifs à FCF nul ou négatif parmi les cinq exercices du score.
Il accepte un entier de 0 à 5, limite incluse, et s’applique aussi aux scénarios
DCF. Un dépassement apparaît dans `screen_reasons` sous
`FCF_NONPOSITIVE_STREAK_ABOVE_THRESHOLD` ; un score indisponible laisse la
décision indéterminée. Sans cette option, les décisions sont inchangées. Ce
filtre descriptif ne certifie pas les données ni les performances.

L'option `min_positive_fcf_years` exige un nombre minimal d'exercices à FCF
strictement positif parmi les cinq exercices du score (entier de 0 à 5, seuil
inclus). Elle s'applique au filtre principal et aux scénarios DCF ; un échec
apparaît sous `FCF_POSITIVE_YEARS_BELOW_THRESHOLD`. Si le score est indisponible,
la décision reste indéterminée. Ce seuil est indépendant du point de croissance
du score et reste réservé à la recherche.

### Ligne de commande de recherche hors ligne

Le même filtre est accessible sans réseau ni base de données :

```bash
python3 -m buffettvalue.research_cli --company-facts companyfacts.json --input research.json
```

`research.json` contient `prices` (liste d'objets `date`, `price`, `currency`,
avec `currency` égal à `USD`), `growth`, `discount`, `terminal_growth`, `years`,
`net_debt_usd`, `min_quality` et `min_margin`. Les limites facultatives
`max_fcf_age_days` et `max_shares_age_days` ont les mêmes valeurs par défaut que
l'API Python. Toutes les hypothèses sont explicites et fixes sur l'historique.
Le résultat JSON est écrit sur la sortie standard ; les erreurs sont écrites sur
la sortie d'erreur avec un code de retour 2. Les fichiers et prix fournis ne sont
pas certifiés : les résultats restent réservés à la recherche, sans ordre.

Les flux opérationnels et investissements du même exercice sont associés uniquement
si leurs faits retenus partagent un numéro de dépôt (`accn`) lorsqu'il est fourni.
Une révision partielle peut donc exclure cet exercice jusqu'à ce que les deux faits
proviennent d'un même dépôt. Si les deux faits ne comportent aucun numéro de dépôt,
leur rapprochement reste accepté pour les fichiers locaux simplifiés, sans vérification
de provenance, uniquement si leurs dates de dépôt sont identiques. Une date identique
ne prouve pas qu'ils proviennent du même dépôt ; le résultat reste réservé à la recherche.
Un doublon sans numéro ne suffit pas à rapprocher des faits lorsque l'un des deux
comporte aussi un numéro de dépôt : dans ce cas, un numéro commun est nécessaire.
Lorsque plusieurs dépôts distincts à la même date contiennent chacun les deux
faits, même avec des valeurs identiques, leur ordre est inconnu : l'exercice est
non résolu jusqu'à une révision ultérieure permettant d'identifier un seul dépôt.
La même règle s'applique au nombre d'actions pour une date de référence donnée,
y compris lorsque les faits proviennent des taxonomies DEI et US-GAAP : des
dépôts distincts le même jour rendent les actions non résolues, même si les
valeurs concordent. Le DCF et la sélection sont suspendus ; le score FCF reste
disponible. Une révision ultérieure unique peut rétablir le DCF.

Un investissement négatif dans le fait le plus récent, ou un FCF dont le calcul
dépasse la plage numérique, rend l'exercice non résolu. Une valeur antérieure ne
remplace pas silencieusement cette révision ; score et DCF sont alors suspendus si
c'est le dernier exercice, jusqu'à disponibilité de faits utilisables.

### Horizon de rendement facultatif

Pour comparer des observations à un horizon plus homogène, fournir ensemble les
entiers `forward_days` (strictement positif) et `max_forward_delay_days` (positif
ou nul) à `screen_backtest` ou dans le JSON de recherche. Pour chaque date, le
rendement utilise le premier prix observé à partir de la date cible, au plus tard
`max_forward_delay_days` jours après celle-ci. `forward_date` et `forward_return`
valent `null` si aucun prix ne respecte ce délai. La moyenne `mean_forward_return`
ne comprend que les observations sélectionnées avec un prix admissible ;
`selected_without_forward_return` compte les sélections exclues, y compris en fin
d'échantillon. `mean_next_price_return` vaut alors `null`. Sans ces paramètres,
le comportement et la moyenne entre prix successifs restent inchangés.

Les prix futurs servent uniquement au calcul du rendement, jamais à la sélection.
Les fenêtres peuvent se chevaucher et la disponibilité des prix peut biaiser la
moyenne ; les dividendes, frais et fractionnements ne sont pris en compte que
si leurs options respectives sont fournies. Aucune transaction n’est modélisée.

### Comparaison facultative à un indice

Le paramètre `benchmark_prices` de `screen_backtest`, également accepté dans le
JSON de recherche, contient une liste locale d'observations `date`, `price` et
`currency` (`USD`), strictement chronologiques et de prix positifs. Pour chaque
intervalle de prix de l'action, le rendement de l'indice utilise exactement les
mêmes dates de début et de fin, y compris avec l'horizon facultatif ; aucune
interpolation n'est effectuée. `benchmark_return` et `excess_return` sont `null`
si une date manque. La section `screen.benchmark` donne les moyennes de rendement
de l'action, de l'indice et de leur différence sur les seuls intervalles sélectionnés
et appariés, ainsi que les nombres d'intervalles appariés et non appariés. Les
sélections sans rendement de l'action ne sont pas comptées dans ces deux nombres.
Une liste vide est admise et indique une absence de couverture. Les données et la
comparabilité de l'indice ne sont pas vérifiées ; les résultats restent des
observations de recherche, sans dividendes, frais ni stratégie investissable.

Les comparaisons au benchmark des intervalles sélectionnés, rejetés et
sélectionnés sans chevauchement exposent également les distributions des
rendements de l'action, de l'indice et de leur différence. Elles portent toutes
sur les mêmes intervalles appariés que les moyennes ; les nombres positifs,
nuls et négatifs de la distribution de différence indiquent respectivement les
surperformances, égalités et sous-performances observées. Les intervalles sans
indice sont exclus, et un échantillon vide produit des bornes et une médiane
`null`. Ces écarts de prix descriptifs ne corrigent pas les biais d'échantillon.

Un nombre d’actions le plus récent nul, négatif ou contradictoire est signalé
`UNRESOLVED` : aucun ancien nombre ne le remplace silencieusement. Le DCF et
la décision du filtre restent suspendus jusqu’à une correction utilisable. La
date de dépôt est toujours décalée d’un jour dans la recherche historique ;
le score de qualité FCF reste disponible indépendamment des actions.

Une révision numérique invalide (valeur absente, non numérique ou non finie) d'un
flux annuel ou du nombre d'actions est également signalée `UNRESOLVED`. Une valeur
antérieure n'est pas utilisée à sa place ; une correction ultérieure peut rétablir
le calcul après le décalage habituel d'un jour. Ces contrôles ne certifient pas les
données fournies localement.

Une date de début absente ou invalide sur un flux annuel 10-K/10-K/A est
également considérée comme non résolue pour sa date de fin. Elle bloque le FCF
correspondant si elle est au moins aussi récente que la dernière version annuelle
valide ; une correction annuelle déposée plus tard peut rétablir le calcul. Une
date de fin plus récente non résolue suspend ainsi le score et le DCF, après le
décalage habituel d'un jour. Les faits de durée valide mais non annuelle restent
exclus de l'historique annuel.

### Dette nette datée facultative

Pour éviter d'appliquer une seule dette à toutes les dates, `backtest` et
`screen_backtest` acceptent `net_debt_history`, également disponible dans le JSON
CLI : une liste chronologique stricte d'objets comme
`{"available_date":"2026-02-15","net_debt_usd":100,"currency":"USD"}`.
Les valeurs peuvent être négatives (trésorerie nette). Une observation utilise la
valeur dont la date de disponibilité est la plus récente **avant** la date du prix ;
le jour même est exclu, comme pour les dépôts SEC. Avant la première disponibilité,
ou avec une liste vide, le DCF et la décision du filtre sont absents. Chaque
observation affiche la valeur et sa date ou le statut `MISSING`. La valeur requise
`net_debt_usd` reste une hypothèse fixe utilisée uniquement lorsque l'historique
est omis. Le paramètre facultatif `max_net_debt_age_days` (entier positif ou nul) impose
un âge maximal inclus, calculé depuis la date de disponibilité jusqu'à la date
du prix. Une dette `STALE` reste visible avec son `age_days`, mais suspend le DCF
et la décision du filtre jusqu'à une observation récente. Ce paramètre exige un
historique ; sans lui, aucune limite n'est appliquée. Une date de disponibilité
n'est pas nécessairement la date économique du bilan : ce contrôle ne certifie
pas la fraîcheur réelle de la dette. Dates et montants
restent non vérifiés ; croissance et autres hypothèses restent fixes et tous les
résultats restent réservés à la recherche.

La section `screen.coverage` compte toutes les observations sélectionnées, rejetées
ou indécidables, ainsi que les sélections sans rendement disponible. La section
`screen.non_overlapping` fournit une seconde moyenne descriptive : elle retient
chronologiquement le premier intervalle sélectionné avec rendement disponible,
puis le premier dont le début est égal ou postérieur à la fin du précédent. Les
intervalles sélectionnés qui se chevauchent sont comptés dans
`skipped_overlapping_intervals` ; ceux sans rendement ne bloquent pas les suivants.
Les résultats habituels restent inchangés. Avec un indice, les moyennes de cette
section utilisent uniquement les intervalles retenus avec les deux dates d'indice ;
les intervalles sans indice sont comptés séparément. Ce filtrage ne corrige pas les
biais de disponibilité et ne représente pas une stratégie ou un portefeuille.

### Dette nette issue des faits SEC (optionnelle)

Pour une approximation fondée sur le bilan SEC, ajouter `"net_debt_source": "SEC"`
aux paramètres de recherche ou au JSON CLI. Le pont utilise les montants
instantanés en USD de dette à terme courante et non courante, papier commercial
et passifs de location financière courants et non courants, moins la trésorerie :

`LongTermDebtCurrent + LongTermDebtNoncurrent + CommercialPaper + FinanceLeaseLiabilityCurrent + FinanceLeaseLiabilityNoncurrent - CashAndCashEquivalentsAtCarryingValue`.

Les trois composantes supplémentaires sont ajoutées uniquement lorsqu'elles sont
publiées dans le même dépôt que les faits de base. Si une composante a été
observée dans un bilan antérieur et est omise du bilan retenu, le calcul reste
`UNRESOLVED`; elle n'est pas supposée disparue. Les montants doivent être
non négatifs, instantanés, porter sur la même date de bilan, date de dépôt et
accession 10-K ou 10-Q. Une composante absente du jeu de faits disponible,
invalide, contradictoire ou issue d'une révision partielle suspend le DCF sans
revenir silencieusement à un bilan antérieur.

Les agrégats `LongTermDebt` et `FinanceLeaseLiability` sont des contrôles de
rapprochement, jamais des montants ajoutés une seconde fois. S'ils sont publiés,
ils doivent provenir du même dépôt et égaler respectivement les composantes de
dette à terme et de location financière. Toute différence, accession ou date de
dépôt différente rend le calcul `UNRESOLVED`. Les tags alternatifs ou à périmètre
ambigu `ShortTermBorrowings`, `ShortTermDebtCurrent`, `DebtCurrent`,
`LongTermDebtAndFinanceLeaseObligationsCurrent`,
`LongTermDebtAndFinanceLeaseObligationsNoncurrent` et
`LongTermDebtAndCapitalLeaseObligations` restent bloquants sauf déclaration
explicite à zéro dans le même dépôt. Le champ `reason` vaut alors
`UNMODELED_DEBT_COMPONENT` et `component` nomme le tag. L'absence de tags ne
prouve pas l'absence de toutes les autres obligations.

La politique exclut explicitement les passifs de location opérationnelle
(`OperatingLeaseLiabilityCurrent` et `OperatingLeaseLiabilityNoncurrent`) du
pont de dette nette ; les flux locatifs opérationnels restent dans les flux de
trésorerie utilisés par le DCF. Cette exclusion est documentée et affichée dans
`excluded_operating_lease_tags`. Elle ne certifie ni l'exhaustivité ni la
disponibilité historique des données. Le résultat reste réservé à `RESEARCH_ONLY`
et ne rend pas un portefeuille PAPER éligible.

Les dépôts du jour du prix sont exclus. L'option est incompatible avec
`net_debt_history` ; `net_debt_usd` reste requis pour compatibilité mais n'est
pas utilisé dans ce mode. `max_net_debt_age_days`, si fourni, mesure l'âge depuis
la date du bilan et suspend le DCF au-delà du seuil inclus. Cette formule couvre
uniquement les tags listés et ne transforme pas les autres présentations
comptables en montants comparables ; l'absence d'un tag ne signifie pas une
valeur nulle.

Lorsque le calcul est disponible, `components_usd` expose les trois faits de base,
`included_additional_debt_usd` les dettes supplémentaires effectivement incluses,
`not_reported_additional_debt_tags` liste les tags supplémentaires absents de
l'historique de dépôt disponible ; ils sont omis du montant, sans être affirmés
nuls,
`reconciled_debt_aggregates_usd` les contrôles d'agrégats et
`reported_zero_unmodeled_components` les tags bloquants déclarés à zéro dans le
même dépôt. Les tags absents de ces listes ne sont pas supposés nuls. Avec la date
et l'accession, ces éléments permettent de rapprocher le pont entre valeur
d'entreprise et valeur des actions dans le DCF. Ils restent visibles si la dette
devient périmée ; aucune preuve de rapprochement n'est émise pour une dette non
résolue.

La section `screen.rejected` décrit aussi les observations pour lesquelles le filtre
renvoie explicitement `false` : nombre d'intervalles avec rendement, nombre sans
rendement et moyenne des rendements. Elle utilise les mêmes dates de rendement
que les sélections, y compris l'horizon facultatif. Les observations indécidables
n'appartiennent à aucun des deux groupes. Avec un indice, `rejected.benchmark`
indique les intervalles appariés ou sans indice et les moyennes sur les seuls
intervalles appariés. Les fenêtres peuvent se chevaucher et les groupes peuvent
couvrir des dates différentes : ces moyennes ne démontrent pas l'effet causal du
filtre ni une performance investissable.

### Hypothèses DCF datées facultatives

`assumptions_history` permet de fournir à `backtest`, `screen_backtest` ou dans le
JSON CLI une liste strictement chronologique, par exemple :

```json
[{"available_date":"2026-02-15", "growth":0.03, "discount":0.10,
  "terminal_growth":0.02, "years":10}]
```

Chaque observation utilise les hypothèses dont la date de disponibilité est la
plus récente strictement avant celle du prix. Avant la première date, ou si la
liste est vide, le DCF et la décision sont absents ; les hypothèses fixes requises
ne servent pas de remplacement. `dcf_assumptions` expose les hypothèses utilisées
et leur date. Sans cet historique, le comportement antérieur reste inchangé.
Les hypothèses fixes restent requises et validées pour compatibilité. Les dates et
hypothèses fournies ne sont pas vérifiées : ce résultat reste réservé à la recherche
et ne constitue pas une archive certifiée ni une autorisation d'ordre.

Chaque observation expose `dcf_blockers`, les causes simultanées qui empêchent le
calcul (FCF, actions, dette ou hypothèses absents, périmés ou non résolus).
Le filtre expose aussi `screen_reasons` : causes d'absence de score ou de DCF,
seuils non atteints, ou valeur intrinsèque non positive. Une sélection a une liste
vide. Plusieurs raisons peuvent coexister, y compris lorsqu'une autre entrée rend
la décision indécidable. `screen.reason_counts` compte les observations portant
chaque raison ; ces nombres ne sont donc pas exclusifs et ne s'additionnent pas
nécessairement au nombre d'observations. Ces diagnostics ne certifient pas les
entrées ni la qualité du filtre.

Le paramètre facultatif `max_assumptions_age_days` limite l'âge des hypothèses
DCF datées ; il exige `assumptions_history` et un entier positif ou nul. L'âge est
calculé depuis `available_date` jusqu'à la date du prix, avec un seuil inclus.
Les hypothèses périmées restent visibles avec le statut `STALE` et leur `age_days`,
mais le DCF et la décision du filtre sont suspendus jusqu'à une nouvelle hypothèse
disponible. Le jour de disponibilité reste exclu. Sans limite, les hypothèses
datées restent disponibles sans expiration. Cette limite mesure l'âge déclaré,
sans vérifier la qualité ou la disponibilité historique des hypothèses.

Les numéros de dépôt connus utilisés pour rapprocher les flux annuels ou les
composantes de dette doivent aussi porter la même date de dépôt. Un numéro
de dépôt annuel mal formé rend la révision concernée non résolue, sans retour
automatique à une valeur antérieure. Le décalage d’un jour et la suspension
du DCF et du filtre continuent de s’appliquer dans la recherche historique.

Pour la dette SEC, chaque fait retenu à la dernière date de dépôt doit porter
un numéro de dépôt non vide, y compris les doublons de même valeur ; un doublon
sans provenance rend le bilan non résolu. Le nombre d'actions est un fait
instantané : une période `start` ou un numéro de dépôt fourni mais mal formé
rend la dernière observation non résolue. Les fichiers simplifiés sans numéro
de dépôt restent admis pour les actions. Une correction ultérieure peut rétablir
le DCF ; le score FCF reste indépendant des actions et de la dette.
Plusieurs dépôts de dette complets à la même date rendent également le bilan non
résolu, même si leurs valeurs concordent : aucun dépôt unique ne peut être attribué.

Un fait de dette SEC portant une date `start` n'est pas un fait instantané valide.
S'il appartient au dernier bilan ou à sa dernière révision, la dette devient
`UNRESOLVED` et suspend le DCF et le filtre jusqu'à une correction complète.
De même, un fait de dette ou d'une composante non modélisée issu d'un formulaire
autre que 10-K, 10-K/A, 10-Q ou 10-Q/A ne peut pas être ignoré s'il concerne
le dernier bilan ou sa dernière révision ; la dette reste non résolue jusqu'à
une correction périodique complète. Le décalage de publication s'applique aussi.

Chaque FCF annuel expose `accession`, le numéro de dépôt commun aux deux flux,
ou `null` si les deux faits simplifiés sont sans numéro. Les actions exposent
`accessions` pour les numéros connus des observations retenues et
`provenance_complete`, faux si l'une d'elles ne porte pas de numéro. Ces champs
permettent de retracer les entrées sans certifier leur provenance. Un numéro
annuel composé uniquement d'espaces est invalide et rend la dernière révision
non résolue ; une correction ultérieure peut rétablir le score et le DCF après
le décalage d'un jour.

### Sensibilité DCF facultative

`dcf_scenarios` accepte de 1 à 20 scénarios nommés, aussi bien dans les fonctions
Python que dans le JSON CLI, par exemple :

```json
[{"name":"prudent", "growth":0.01, "discount":0.12,
  "terminal_growth":0.01, "years":10}]
```

Chaque observation expose pour chaque scénario ses hypothèses et son DCF, calculé
avec les mêmes FCF, actions, dette et cours que le DCF principal. Les scénarios sont
suspendus lorsque les entrées communes sont bloquées, notamment en cas de données périmées ou
d'hypothèses datées manquantes. Ils ne modifient ni la décision du filtre ni ses
statistiques. Ces hypothèses fixes sont appliquées rétrospectivement : leur
existence ou disponibilité historique n'est pas vérifiée. Elles illustrent une
sensibilité, pas une prévision, et restent réservées à la recherche.

Chaque observation expose aussi `dcf_scenario_range` : les nombres de scénarios
disponibles, bloqués et hors plage numérique, ainsi que les valeurs intrinsèques
par action minimale et maximale parmi les seuls scénarios disponibles. Les listes
`minimum_scenarios` et `maximum_scenarios` conservent tous les noms à égalité ;
sans scénario disponible, les bornes sont `null` et les listes vides. Cette plage
dépend uniquement des scénarios fournis, ne comprend pas implicitement le DCF
principal et ne modifie pas la sélection. Elle ne représente ni une prévision ni
un intervalle de confiance.

Le filtre expose aussi `screen_selected` pour chaque scénario et un tableau
`scenario_screens` : nombres de décisions sélectionnées, rejetées et
indécidables, intervalles sélectionnés avec ou sans rendement et moyenne des
rendements disponibles. Il utilise les mêmes seuils, fenêtre et horizon que le
filtre principal. Les intervalles peuvent se chevaucher ; la moyenne ne décrit
pas une performance investissable. Ces résultats ne changent pas le filtre principal.

Le résultat DCF inclut une décomposition vérifiable : `projections` présente le
FCF projeté et sa valeur actualisée pour chaque année ; `forecast_present_value`
est leur somme. `terminal_value` et `terminal_present_value` montrent la valeur
terminale avant et après actualisation. `enterprise_value` additionne les deux
valeurs actualisées, puis `equity_value` déduit la dette nette (une valeur négative
représente une trésorerie nette). Ces montants utilisent la même devise que les
entrées ; ils ne certifient ni les hypothèses ni les données. Cette décomposition
est aussi disponible dans les DCF et scénarios du backtest de recherche.
`terminal_share_of_enterprise_value` mesure la part de la valeur d'entreprise
attribuée à la valeur terminale actualisée, avant déduction de la dette nette.
Une part élevée indique une forte dépendance aux hypothèses au-delà de l'horizon
explicite ; elle ne constitue pas un score ni une décision. Elle vaut `null`
si le FCF initial ou la valeur d'entreprise n'est pas positif.

Si un DCF dépasse la plage numérique, l'observation conserve ses données et son
score qualité mais son DCF et la décision du filtre sont absents ;
`dcf_blockers` et `screen_reasons` indiquent `DCF_OUT_OF_RANGE`. Les autres
observations restent calculables. Chaque scénario indique `status` : `AVAILABLE`,
`BLOCKED` si les entrées communes sont indisponibles, ou `OUT_OF_RANGE` si son propre
calcul dépasse la plage numérique. Un scénario hors plage ne modifie ni le DCF
principal ni la décision du filtre ; inversement, un dépassement numérique du DCF
principal ne bloque pas un scénario calculable. Les hypothèses invalides restent des erreurs
d'entrée et ne sont pas transformées en observations indécidables.

### Fenêtre d'évaluation facultative

`screen_backtest` et le JSON CLI acceptent `evaluation_start` et `evaluation_end`
(dates ISO inclusives, chacune facultative). Seuls les prix compris dans cette
fenêtre participent aux observations et aux statistiques. Les rendements, y
compris ceux à horizon fixe et ceux de l'indice, ne peuvent pas utiliser un prix
postérieur à la fin de la fenêtre. Il faut au moins deux prix dans la fenêtre ;
la série complète doit rester valide et strictement chronologique. Les faits SEC
et hypothèses datées antérieurs restent utilisables selon leurs règles habituelles.
La fenêtre appliquée est indiquée dans `evaluation_window`. Sans fenêtre, le
comportement existant est conservé. Choisir une fenêtre ne vérifie pas les données
ni ne supprime les biais de sélection ; les résultats restent de la recherche.

### Délai de publication SEC configurable

`sec_filing_lag_days` permet de choisir un délai conservateur en jours calendaires
pour `backtest`, `screen_backtest` et le JSON CLI. Il doit être un entier d'au
moins 1 et vaut 1 par défaut. À une date de prix donnée, les faits SEC déposés
jusqu'à la date du prix moins ce délai, incluse, sont utilisés pour les flux,
les actions et, si sélectionnée, la dette SEC. Par exemple, avec un délai de 3
jours, un dépôt du 15 février devient utilisable le 18 février. Les historiques
fournis séparément de dette et d'hypothèses conservent leur propre règle : leur
jour de disponibilité est exclu. Le délai ne vérifie pas l'heure de publication,
les révisions historiques ou la disponibilité des autres entrées ; les résultats
restent réservés à la recherche et ne permettent aucun ordre.

Une date de dépôt absente ou invalide sur un fait utilisé ne permet pas de le
situer dans le temps : l'analyse échoue avec une erreur plutôt que d'utiliser
silencieusement une valeur plus ancienne. Une date de fin absente ou invalide
fait également échouer l'analyse dès que son dépôt est inclus dans la date de
référence ; avant cette date, le fait futur est ignoré. Ces contrôles s'appliquent
aux flux annuels, aux actions et, lorsqu'elle est demandée, à la dette SEC. Un
fichier invalide doit être corrigé ou remplacé ; même corrigées, les données ne
sont pas certifiées et restent réservées à la recherche.

Une date de fin postérieure à la date de dépôt est également rejetée dès que
ce dépôt entre dans la date de référence. Elle ne peut donc pas masquer une
révision invalide en laissant apparaître une ancienne valeur comme actuelle.

### Croissance implicite du cours

Chaque observation de `backtest` avec un DCF disponible comprend `implied_growth` :
la croissance annuelle constante du FCF qui reproduit le cours dans le même modèle,
avec les mêmes actions, dette, horizon, taux d'actualisation et croissance terminale.
La recherche est bornée entre -99 % et +100 % par an ; `BELOW_RANGE` et
`ABOVE_RANGE` signalent un cours hors de cette plage, `NONPOSITIVE_FCF` un FCF
initial non positif, et `OUT_OF_RANGE` un calcul numérique impossible. Le champ
vaut `null` lorsque le DCF est bloqué. Cette inversion est une illustration des
hypothèses du modèle, pas une prévision ; elle ne modifie pas la sélection du filtre
et n'utilise aucun cours futur. Les résultats restent réservés à la recherche.

### Base de FCF sur cinq ans

L'option `fcf_basis: "five_year_average"`, acceptée par `backtest`,
`screen_backtest` et le JSON CLI, remplace le dernier FCF par la moyenne
arithmétique des cinq derniers FCF annuels consécutifs disponibles à chaque
observation. Le même montant sert au DCF principal, aux scénarios et à la
croissance implicite. `fcf_basis` dans chaque observation indique le montant
USD et les dates de fin des exercices utilisés. Sans cinq exercices consécutifs
utilisables, le DCF et la décision sont suspendus avec le diagnostic
`FCF_BASIS_UNAVAILABLE` ; les contrôles de fraîcheur et de provenance habituels
s'appliquent aussi. La valeur par défaut `latest` conserve le comportement
existant. Cette moyenne historique ne garantit pas la normalisation économique
des flux et les résultats restent non certifiés et réservés à la recherche.

L'option `fcf_basis: "five_year_median"` utilise, dans les mêmes interfaces,
la médiane des cinq derniers FCF annuels consécutifs. Elle réduit l'influence
d'une valeur extrême unique sur la base de valorisation, sans éliminer les
biais ni garantir un flux normalisé. Les mêmes contrôles de disponibilité,
fraîcheur et provenance s'appliquent ; la base alimente le DCF principal,
les scénarios et la croissance implicite. Les résultats restent non certifiés
et réservés à la recherche.

L'option `fcf_basis: "five_year_minimum"` utilise le plus faible des cinq
FCF annuels consécutifs disponibles à la date d'observation, y compris s'il
est nul ou négatif. Elle applique les mêmes contrôles et alimente les mêmes
calculs que la médiane. C'est un scénario fondé sur le passé, pas une borne
garantie des flux futurs ; les données et résultats restent réservés à la
recherche.

Les sections `screen`, `screen.rejected`, `screen.non_overlapping` et chaque
élément de `scenario_screens` exposent aussi `return_distribution` : nombre
d'intervalles, minimum, médiane, maximum et nombres de rendements négatifs,
nuls et positifs. La médiane est la moyenne des deux valeurs centrales lorsque
le nombre d'intervalles est pair. Les observations sans rendement sont exclues ;
pour un échantillon vide, les trois valeurs sont `null` et les nombres sont nuls.
Ces statistiques utilisent les mêmes intervalles et le même horizon que chaque
section. Elles décrivent les prix fournis, sans corriger les chevauchements,
dividendes, frais ou biais de sélection.

### Distributions en espèces dans la recherche

Le filtre hors ligne accepte facultativement `cash_distributions`, une liste locale
strictement chronologique d'objets `{"date": "2024-06-01", "amount": 0.25,
"currency": "USD"}`. La date est la date ex-dividende et le montant est en USD
par action. Pour chaque intervalle de prix disponible, le résultat supplémentaire
`cash_distribution_return` ajoute les distributions dont la date est strictement
postérieure au début et antérieure ou égale à la fin : `(prix final - prix initial +
somme des distributions) / prix initial`. Les moyennes et distributions des
intervalles sélectionnés et rejetés figurent dans `screen.cash_distribution_returns`.
La série vide signifie explicitement aucune distribution ; son omission conserve
la sortie historique. Utiliser des prix non ajustés pour les dividendes, des montants
compatibles avec les éventuels ajustements de fractionnement, et une série complète :
aucune de ces conditions n'est vérifiée. Les distributions ne sont pas réinvesties ;
impôts et frais sont ignorés. Les résultats restent non certifiés et réservés à la
recherche ; les comparaisons au benchmark existantes restent fondées sur les prix.

La section `screen.calendar_year_cohorts` ventile les observations par année
civile de décision. Pour les décisions sélectionnées et rejetées, elle indique le
nombre d'observations, celles sans rendement, le rendement moyen et sa distribution ;
les décisions indécidables sont comptées séparément. Le rendement utilise le même
horizon et la même fenêtre que le filtre principal, même si sa date finale tombe
l'année suivante. Ces cohortes décrivent les rendements de prix avant coûts et
distributions ; les fenêtres peuvent se chevaucher et les petits échantillons ou
les données manquantes peuvent rendre la comparaison trompeuse. Ce n'est pas une
performance investissable.

### Sensibilité aux coûts hypothétiques

`screen_backtest` et le JSON CLI acceptent `one_way_cost_bps`, un coût par
transaction en points de base, compris entre 0 inclus et 10 000 exclu. Pour
chaque intervalle disponible, `cost_adjusted_return` applique ce coût au prix
d'entrée et au produit de la vente : `(prix final × (1 - coût) + distributions) /
(prix initial × (1 + coût)) - 1`. Les distributions ne sont incluses que si
`cash_distributions` est fourni et ne subissent pas de coût de vente. La section
`screen.cost_sensitivity` résume séparément les intervalles sélectionnés et rejetés.
L'horizon et la fenêtre d'évaluation existants s'appliquent ; les intervalles sans
prix final sont exclus. L'option ne modifie ni les décisions ni les statistiques
existantes, et les comparaisons à l'indice restent avant coûts. Ces intervalles
indépendants peuvent se chevaucher ; ce calcul simplifié ne modélise ni fiscalité,
liquidité, frais fixes ni portefeuille, et ne constitue pas un ordre ou une
performance investissable. Les données restent non certifiées et réservées à la
recherche.

Pour les faits SEC du même jour, plusieurs numéros d'accès sans ordre temporel
fiable ne sont pas assemblés si une déclaration concurrente ne contient qu'une
partie des éléments nécessaires. Le FCF ou la dette nette reste alors non résolu
jusqu'à une déclaration ultérieure cohérente. Chaque FCF annuel expose aussi
`provenance_complete` : `false` signale qu'au moins un fait retenu n'a pas de
numéro d'accès, même si un autre fait identique en possède un. Ces contrôles ne
certifient pas les données ni leur disponibilité historique.

Le score qualité calculable expose `evidence` : les cinq exercices utilisés,
leurs FCF, dates de dépôt, numéro d'accès et indicateur de provenance disponibles,
ainsi que `positive_fcf_point` pour chaque exercice. `growth_point` indique le
point attribué lorsque le dernier FCF dépasse le premier. La somme de ces points
reconstitue le score ; aucune preuve de score n'est émise lorsque celui-ci est
indisponible. Les dates suivent le délai SEC appliqué à chaque observation ; elles
ne certifient pas les faits ni leur disponibilité historique.

### Baisse maximale observée

L'option booléenne `observed_drawdown` de `screen_backtest` et du JSON CLI
ajoute `observed_max_drawdown` à chaque observation ayant un rendement disponible.
Elle mesure la plus forte baisse entre un sommet et un cours ultérieur parmi les
prix fournis, début et fin de l'intervalle inclus. Une valeur de zéro signifie
qu'aucune baisse n'a été observée ; une absence de cours final produit `null`.
La section `screen.observed_drawdown` présente séparément les distributions des
intervalles sélectionnés et rejetés. Les décisions indécidables sont exclues.
La fenêtre et l'horizon existants s'appliquent, sans changer les décisions ni les
rendements. Les cours intermédiaires ne servent qu'au diagnostic après décision.
Les observations clairsemées peuvent masquer des baisses, et les prix doivent
être comparables (notamment après fractionnement). Dividendes, frais et liquidité
sont exclus ; cette mesure ne décrit pas le risque d'un portefeuille et reste
réservée à la recherche non certifiée.

### Rendements annualisés descriptifs

L'option booléenne `annualized_returns` de `screen_backtest` et du JSON CLI
ajoute à chaque observation `annualized_return` : durée en jours calendaires,
rendement de prix annualisé et statut. La formule est `(prix final / prix initial)
** (365 / durée) - 1`, avec les mêmes dates de fin et la même fenêtre que le
rendement principal. `NO_ENDPOINT` indique l'absence de prix final ; `OUT_OF_RANGE`
signale un résultat trop grand pour être représenté. La section
`screen.annualized_returns` présente les distributions des résultats disponibles
et compte les dépassements séparément pour les décisions sélectionnées et rejetées.
Les décisions indécidables sont exclues de ces distributions. L'option ne modifie
ni les décisions ni les autres statistiques.

Cette annualisation extrapole un rendement observé, notamment sur des intervalles
courts ; elle ne prédit pas un rendement annuel. Les intervalles peuvent se
chevaucher et les prix sont non certifiés ; distributions, coûts et fiscalité ne
sont pas inclus. Ce diagnostic reste réservé à la recherche et ne représente pas
une performance investissable.

### Fractionnements d'actions déclarés localement

L'option `share_splits` de `backtest`, `screen_backtest` et du JSON CLI accepte
une liste chronologique stricte, par exemple `[{"effective_date":"2026-03-02",
"ratio":2}]`. Le ratio représente le nombre de nouvelles actions pour une
ancienne ; un regroupement utilise un ratio inférieur à 1. À chaque date de prix,
les événements postérieurs à la date de référence des actions SEC et effectifs au
plus tard ce jour multiplient le nombre d'actions utilisé par le DCF principal,
les scénarios et la croissance implicite. Les événements futurs ne sont pas utilisés.
`share_adjustment` expose les actions déclarées, les événements appliqués et le
nombre ajusté ; le fait SEC original reste inchangé. Un résultat numérique hors
plage suspend la valorisation et le filtre. L'omission conserve le comportement
antérieur ; une liste vide indique qu'aucun événement n'a été fourni.

Cette liste locale n'est ni vérifiée ni garantie complète. Elle suppose que le
nombre d'actions SEC correspond à sa date de référence et n'a pas déjà été ajusté
pour un événement ultérieur. Les prix et distributions doivent être exprimés par action dans les unités en vigueur
à leur date, sans ajustement rétrospectif des fractionnements déclarés. Les rendements
utilisent les ratios effectifs entre le début exclu et la fin incluse ; les distributions
sont multipliées par le nombre d’actions détenues à leur date. Les rendements
annualisés, les baisses observées et les comparaisons utilisent aussi ces ratios.
Les prix de référence restent fournis séparément et doivent être comparables. Elle ne modélise
pas les émissions, rachats ou autres changements du nombre d'actions. Les résultats
restent non certifiés et réservés à la recherche.

### Filtre facultatif de dépendance à la valeur terminale

`screen_backtest` et le JSON CLI acceptent `max_terminal_share`, un nombre fini
entre 0 et 1 inclus. Une valorisation dont la part terminale actualisée dans la
valeur d'entreprise dépasse ce seuil est rejetée avec le motif
`TERMINAL_SHARE_ABOVE_THRESHOLD` ; l'égalité est acceptée. Une part indisponible
rend la décision indéterminée. La règle s'applique aussi indépendamment à chaque
scénario DCF et à ses statistiques, sans modifier les valorisations. Le seuil
apparaît dans `screen` et son omission conserve les décisions existantes. Cette
mesure dépend entièrement des hypothèses du DCF et ne certifie ni les données ni
les résultats, qui restent réservés à la recherche.

### Régularité des améliorations du FCF

Le bloc `quality.resilience` indique `fcf_improvement_years`, le nombre de hausses
strictes du FCF entre deux exercices consécutifs parmi les cinq exercices du score
(de 0 à 4). Une égalité ne compte pas comme une hausse ; une amélioration peut
partir d'un FCF négatif. Ce diagnostic ne modifie pas le score existant.

L'option `min_fcf_improvement_years` de `screen_backtest` et du JSON CLI accepte
un entier de 0 à 4, seuil inclus. Une valeur insuffisante rejette la décision avec
le motif `FCF_IMPROVEMENT_YEARS_BELOW_THRESHOLD` ; elle s'applique également aux
scénarios DCF. Sans score disponible, la décision reste indéterminée. L'omission
de l'option conserve les décisions existantes. Ces comparaisons historiques ne
prévoient pas les flux futurs et restent non certifiées et réservées à la recherche.

Le bloc `resilience` indique aussi `longest_fcf_decline_streak`, le nombre
maximal de baisses strictes consécutives entre les cinq FCF annuels ; une valeur
égale interrompt la séquence. Le filtre facultatif `max_fcf_decline_streak`
accepte un entier de 0 à 4, seuil inclus, dans `screen_backtest` et le JSON CLI.
Son dépassement fournit le motif `FCF_DECLINE_STREAK_ABOVE_THRESHOLD` et rejette
également les scénarios DCF. Sans historique suffisant, la décision reste
indéterminée. Cette mesure descriptive ne modifie pas le score et reste réservée
à la recherche.


## Runner quotidien PAPER isolé

Le cycle relit chaque scénario du scanner et extrait ses hypothèses explicites.
Il recalcule la valeur intrinsèque, la marge et la part terminale avant de
persister le signal. Une liste d’hypothèses seule reste acceptée pour les anciens
appels. Les formats mixtes, les champs en conflit et les résultats divergents
sont rejetés. Le rapport du runner ajoute un code de contrôle DCF en cas
d’échec de ce rapprochement, sans inclure le contenu d’une exception.

Un signal validé reste en attente si aucune séance postérieure n’est disponible.
L’installation d’une correction ne rejoue aucun cycle et ne crée aucun signal
rétroactif.

`python -m buffettvalue.paper_daily_runner` enchaîne le scan SEC/MKD, les candidats
DCF issus de faits déposés et le ledger PostgreSQL BuffettValue isolé. Le runner
reste en recherche seule par défaut; l'activation exige exactement
`PAPER_SIMULATION_ONLY=true`, `BUFFETTVALUE_PAPER_LEDGER_DSN` distinct des DSN
partagés, une politique DCF explicite (`BUFFETTVALUE_DCF_SCENARIO_POLICY`) et une
politique de risque explicite (`BUFFETTVALUE_PAPER_RISK_POLICY`). Le risque ne
peut dépasser les limites existantes du ledger; les paramètres manquants ou
invalides bloquent la création du compte et du cycle. `--status` et
`GET /v1/paper/status` exposent les blockers sans lancer un scan ni écrire dans
le ledger.

La politique DCF doit contenir `policy_id`, `max_net_debt_age_days`, `scenarios`
et `stop_loss_fraction`. Chaque scénario fournit `name`, `growth`, `discount`,
`terminal_growth` et `years`. La politique de risque fournit `policy_id`, le même
`stop_loss_fraction`, `max_positions`, `max_trade_risk_fraction` et
`max_position_equity_fraction`. Aucun de ces inputs n'a de valeur par défaut.

Un candidat dont la première séance post-signal n'a pas encore été publiée reste
`PENDING` avec `FIRST_POST_SIGNAL_SESSION_NOT_YET_PUBLISHED`; le prochain cycle
reessaie cette séance et n'invente aucun cours. L'avertissement
`staged_unverified — simulation PAPER uniquement, non certifiée` accompagne le
rapport, les signaux, les positions et l'historique. Il n'existe aucun chemin
courtier ni ordre réel.

`deploy/systemd/buffettvalue-paper-daily@.*` contient des modèles de service et
de timer uniquement; ils ne sont ni installés ni activés par le dépôt.

### PAPER ledger precision

The simulation runner requires six decimals for quantities and eight for cash and equity.
On the original integer schema, suspend the BuffettValue cycle, back up configuration and
database, verify a separate restore and run `psql -X -v ON_ERROR_STOP=1 -f deploy/sql/paper_precision.sql`
against the isolated BuffettValue database. The script widens only known legacy types and
can be repeated. Compare balances and row counts before resuming the timer. Existing fractional
ledgers require no migration. Roll back to the last compatible fractional release. A legacy
release is safe only with its matching verified backup before any later activity. Never round
a fractional position to restore an integer schema.

### Couverture fondamentale hors ligne

`python -m buffettvalue.coverage index.json quotes.json 2026-12-11` produit du JSON sur la sortie standard.
Le format 1 exige un index `chunks` associant chaque CIK à une paire clé et SHA-256 du JSON
décompressé de `private/<clé>.gz`. Un dossier conserve CIK, symboles, empreinte et heure de
réception de Company Facts, chronologie EDGAR par accession et les observations normalisées
(taxonomie, concept, unité, début ou chaîne vide, fin, acceptation UTC, accession, valeurs,
indicateurs de révision). Les conflits de même date restent dans les observations.
Les flux annuels couvrent 330 à 380 jours. Les marges trimestrielles emploient des flux
10-Q autonomes de 75 à 105 jours lorsqu’ils existent dans l’archive. Les montants cumulés
de deux ou trois trimestres restent séparés.

Les cours par CIK portent `cik, symbol, mic, instrument_id, currency, date, close, observed,
split_quarantine`. Le contrôle strict demande aussi `identity_valid_from, identity_valid_to,
close_time`, la réception de la clôture le jour de la séance et celle des comptes avant la
séance. L’option `--acceptance-only` permet uniquement une étude descriptive sur la référence
courante, avec les dates de dépôt et d’acceptation antérieures à la séance. Aucun des deux
modes ne certifie les compositions historiques ni ne déclenche de signal.

L’option `--reviews dossier` contrôle les empreintes des fichiers `bridges.json`,
`sources.json` et des dépôts primaires archivés sous `private`. Elle rapproche les décompositions
de dette avec l’agrégat déclaré ou la dette longue décomposée et la dette courte explicite.
Les obstacles initiaux restent visibles et les calculs supplémentaires apparaissent sous
`VALUED_WITH_REVIEW`. Les documents non révisés ne sont jamais admis par équivalence.
La sensibilité sur dix ans utilise croissance, actualisation et taux terminal de 1/11/1 %,
3/10/2 % et 5/9/3 %. Seul le scénario central reprend les hypothèses du cycle configuré.

Le ROE exige les fonds propres aux deux bornes de l’exercice dans le même dépôt. Le ROIC
descriptif divise le résultat opérationnel après impôt effectif par la moyenne des fonds
propres de la société mère augmentés de la dette nette aux deux bornes. La conversion du
bénéfice divise le flux de trésorerie opérationnel par le bénéfice net positif.

### Simulation chronologique multi-actifs

`buffettvalue.portfolio_research.simulate` reçoit les séances triées, les cours de clôture
USD, le dernier taux EUR par USD connu avant chaque séance, les valorisations et les dividendes
par date et instrument. Chaque valorisation porte la valeur intrinsèque, la note de résilience,
la date de disponibilité et la concordance du dépôt. La simulation vérifie la date, la note et
la marge puis revérifie le prix d’entrée à la clôture suivante. La sortie suit le même décalage
après franchissement du stop de 10 % ou convergence. Chaque fenêtre démarre avec 500 EUR.
La sélection des identités, le calendrier, les opérations sur titres et la provenance des
cours et des comptes doivent être vérifiés en amont. Les résultats restent exploratoires.

Par défaut le coût de sensibilité vaut 0,50 EUR par exécution, 10 points de base de glissement
et 10 de conversion. Les frais proportionnels sont paramétrables. Les montants fractionnés
sont arrondis par défaut à six décimales vers le bas lorsque `fractional=True`. Le nombre
de positions, le risque théorique au stop frais compris et le poids par ligne sont bornés par
les constantes PAPER. Les dividendes restent des créances brutes indisponibles pour les achats.
Les positions ouvertes sont valorisées sans vente finale fictive.

La rotation est le montant brut des achats et ventes sur le capital de départ. Le ratio de
Sharpe emploie la volatilité d’échantillon des rendements journaliers et le Sortino la moyenne
quadratique de leur partie négative. Les deux utilisent un objectif nul et 252 séances par
an. La durée et le taux de réussite portent sur les positions clôturées. Les ratios avec
dénominateur nul sont absents. L’annualisation du rendement exige au moins 365 jours.

### Provenance des calculs de recherche

Avant chaque calcul SEC et MKD, l’API confirme de nouveau l’association du symbole,
du CIK, du MIC, de la devise et de l’UUID. La période de validité doit couvrir le cours et
la date du contrôle. La sensibilité à dix ans est indépendante des hypothèses saisies.
Elle n’entre jamais dans le calcul d’admission du cycle quotidien.

Le dossier privé du cache SEC conserve le dernier document brut et des archives
`versions/CIK.../<sha256>.gz`. Chaque archive contient une ligne JSON de métadonnées
suivie des octets reçus de la SEC. Le premier enregistrement complet est conservé même
si plusieurs requêtes concurrentes ont reçu la même version. Le condensat est vérifié à
chaque lecture. Le champ `observed_at` horodate la réception locale de la version et ne
sert jamais à reconstituer une date de disponibilité historique antérieure.

### Revue complémentaire de dette du 14 décembre 2026

Le second jeu d’empreintes des deux manifestes conserve les dossiers précédents et ajoute
cinq rapprochements. Chaque règle ci-dessous exige son numéro de dépôt et l’intégrité
du document primaire. Les montants sont en millions de dollars.

| Dépôt SEC | Lecture du bilan et de la note de dette | Dette nette |
|---|---|---:|
| [ICE](https://www.sec.gov/Archives/edgar/data/1571949/000157194926000015/ice-20260930.htm) | Le même sous-total de 2 959 apparaît dans deux rubriques. 2 959 + 20 345 − 936 | 22 368 |
| [LITE](https://www.sec.gov/Archives/edgar/data/1633978/000162828026069615/lite-20260926.htm) | Les 1 360,3 incluent déjà 1 308,8 de convertibles et 51,5 de prêts. 1 360,3 + 39,3 − 1 272,2 | 127,4 |
| [TRMB](https://www.sec.gov/Archives/edgar/data/864749/000086474926000121/trmb-20261002.htm) | La note soustrait la dette à court terme du total. 90,2 + 1 443,3 − 214,5 | 1 319 |
| [VRSK](https://www.sec.gov/Archives/edgar/data/1442145/000143774926035083/vrsk20260820_10q.htm) | Les 18 et 20,8 de locations financières figurent déjà dans les deux sous-totaux. 267,5 + 4 227,8 − 556,8 | 3 938,5 |
| [COO](https://www.sec.gov/Archives/edgar/data/711404/000162828026078440/coo-20261031.htm) | Les locations de 0,5 et 1,4 complètent les soldes de 600,9 et 2 158,3. 601,4 + 2 159,7 − 118,3 | 2 642,8 |

Le bilan combiné, les composantes, la trésorerie et les numéros de dépôt restent liés
à la même version de Company Facts. La consultation de cette revue hors ligne conserve
le rejet initial de la dette par les règles courantes. Seul le calcul de recherche est enrichi.

### Diagnostic local par émetteur

La rubrique **Couverture par émetteur** lit `GET /v1/research/coverage`. Elle distingue les DCF
standards, les calculs complémentaires après revue et les dossiers dont les données sont
reçues à temps. La séance de référence est affichée séparément de la date de réception SEC.
Un indicateur nul reste calculable. Les documents, identifiants techniques, cours et montants
ne sont jamais transmis dans cette vue. Cette route ne calcule aucun signal.

Pour publier une archive locale, exécuter `buffettvalue.coverage` deux fois pour la même
séance, les mêmes émetteurs et les mêmes versions SEC. Conserver les sorties JSON privées
dans `$BUFFETTVALUE_REPORT_DIR/research-coverage` avec pour nom le SHA-256 minuscule du
contenu suivi de `.json`. Après avoir écrit les deux fichiers, remplacer atomiquement le
fichier `manifest.json`. Ce document porte trois champs, `session` au format AAAA-MM-JJ,
`study` pour l’empreinte de la sortie avec `--acceptance-only` et `strict` pour celle sans
cette option. L’absence de fichiers, une empreinte erronée ou deux univers différents
entraînent une réponse 503. Le dossier de publication reste accessible au seul exploitant.
La présence des empreintes garantit la cohérence des fichiers avec le manifeste local.
Elle ne démontre ni l’indépendance des sources ni la validité historique de la composition.

### Sensibilité à la dette non résolue

Le diagnostic hors ligne utilise les archives privées Company Facts déjà reçues.
Exemple de commande depuis la racine du dépôt, avec une date de séance ISO.

```sh
python -m buffettvalue.coverage index.json quotes.json "$SESSION" \
  --acceptance-only --reviews "$REVIEWS" --debt-facts "$FACTS"
```

Le répertoire des archives contient un sous-répertoire par date UTC de réception
et un fichier gzip par empreinte SHA-256 du document décompressé. Le contrôle
porte sur l’URL SEC, le CIK, la réception, l’acceptation, le dépôt, la période,
l’unité, le FCF et le nombre d’actions. Les montants instantanés du bilan doivent
appartenir à un même dépôt et le bilan consolidé doit être équilibré.

Pour une dette comptabilisée au bilan, le plancher brut additionne uniquement
les échéances courantes et non courantes de la dette à long terme. Le plafond
brut correspond à la totalité des passifs comptabilisés. Les autres composantes
peuvent se chevaucher et ne sont jamais additionnées à ces bornes. La trésorerie
est soustraite une fois pour chaque borne de dette nette. Chaque scénario DCF
applique la dette nette maximale à la valeur basse et minimale à la valeur haute.

Le champ optionnel `debt_diagnostic` sert à prioriser les revues. Les conflits
d’agrégats restent exclus. Les intervalles ne couvrent ni les engagements hors
bilan ni l’incertitude sur les hypothèses du modèle. Ils conservent les motifs
d’exclusion, sans valorisation ponctuelle, signal ou admission PAPER. Le mode
fondé sur l’acceptation SEC seule reste exploratoire et ne prouve aucune
disponibilité historique au moment de la décision.

### Disponibilité des indicateurs par entreprise

La commande de recherche peut vérifier les comptes bruts et les tableaux
de dette iXBRL du dossier de revue dont les empreintes sont épinglées.

```sh
python -m buffettvalue.coverage index.json quotes.json "$SESSION" \
  --acceptance-only --reviews "$REVIEWS" --statement-notes \
  --debt-facts "$FACTS" --matrix-facts "$FACTS" > study.json
python -m buffettvalue.coverage index.json quotes.json "$SESSION" > strict.json
```

Les marges, le ROE, le ROIC, la croissance et la conversion du bénéfice
sont calculés séparément. Chaque ratio exige des données USD sur une
période fiscale unique, dans le même dépôt. Les soldes d’ouverture et
de clôture et le chiffre d’affaires comparatif proviennent de ce dépôt.
Le ROE rapproche le résultat attribuable à la société mère et ses capitaux
propres. Les marges trimestrielles utilisent uniquement des durées de
75 à 105 jours dans les 10-Q ou leurs amendements. Un cumul sur neuf
mois ne constitue pas un trimestre.

L’option de revue des notes ne s’applique qu’aux deux dépôts identifiés
dans `statement_notes.py`. Elle rapproche montants courants et non courants,
valeurs nominales et frais d’émission non amortis en évitant les doubles comptes.
Les réceptions tardives et les identités historiques incertaines restent bloquées
en mode strict. Aucune de ces données ne modifie l’univers du scanner.

### Publication des résultats de recherche

Le répertoire privé `research-coverage` contient un manifeste avec la séance
ISO `session`, les empreintes SHA-256 `study` et `strict` et, facultativement,
l’empreinte `windows` des simulations. Chaque objet JSON est nommé avec
son empreinte suivie de `.json`. Installer les fichiers avant de remplacer
atomiquement le manifeste. Conserver le manifeste précédent pour le repli.

L’API publie les dates et motifs de disponibilité des indicateurs, ainsi que
les résultats agrégés des simulations. Les pièces SEC et le journal détaillé
des opérations restent privés. Les coûts sont rapprochés des montants des
transactions, en euros. Le brut rajoute au capital net les commissions, le
glissement et le change réalisés sur les mêmes quantités. Une simulation
sans frais peut changer le dimensionnement et ne mesure pas ce brut. SPY
est converti en euros, dividendes bruts inclus. Les positions ouvertes sont
valorisées sans frais fictifs de liquidation. Les mesures de détention, taux
de réussite et facteur de profit concernent les positions clôturées.

Ces fenêtres se chevauchent et restent exploratoires. Elles ne démontrent
ni la disponibilité historique des données, ni la stabilité hors échantillon.

### Rapprochement de dette par lot de dépôts vérifiés

La commande de couverture accepte aussi `--debt-batch DOSSIER` avec
`--acceptance-only` et `--debt-facts`. Le dossier privé contient le manifeste
`sources.json` dont l’empreinte est épinglée et les documents SEC sous
`private/<sha256-de-l-url>.html.gz`. Le contrôle impose le CIK, la date
d’arrêté, l’identifiant du dépôt, son horodatage d’acceptation, l’URL SEC,
le reçu et l’empreinte du document. Changer de dépôt nécessite une nouvelle
revue de la présentation du bilan et des notes.

Chaque montant standard du rapprochement est relu dans Company Facts et
dans le contexte consolidé du dépôt en USD. Les extensions d’un émetteur
ne servent qu’à vérifier sa propre présentation. Les échéances, le total
comptable et, lorsqu’ils sont rapprochés, le nominal et les frais non
amortis doivent concorder exactement. Aucun montant contradictoire ne peut
être remplacé par une approximation. La trésorerie est soustraite une fois.

Les lignes dont le seul obstacle est la dette portent un champ `debt_batch`
dans le rapport privé. Il distingue les rapprochements, les présentations
non validées et l’absence de pièce primaire dans le lot. Un désaccord sur
une pièce épinglée interrompt le calcul avant publication. Le diagnostic
ne vaut ni admission PAPER ni preuve de disponibilité locale historique.

Le second manifeste étend la revue aux dettes dont la note distingue le
nominal de la valeur comptable et aux locations-financement. Pour chaque
présentation approuvée, le calcul distingue les termes à additionner,
les égalités à contrôler et les composantes déjà comprises dans un total.
Les frais non amortis sont déduits une seule fois. Un désaccord sur un
agrégat exige une justification exacte de la différence entre le nominal
et la valeur au bilan. Les zéros issus de transformations iXBRL exigent
une indication explicite dans le dépôt et la même valeur dans Company
Facts. Une donnée absente, arrondie différemment ou contradictoire ne
permet pas de lever un blocage. Le premier manifeste reste utilisable
pour reproduire le périmètre antérieur.

### Rapprochements des flux dans la matrice de recherche

Pour un même exercice ou trimestre, le chiffre d’affaires consolidé peut
dépasser les seules recettes des contrats clients. En cas de divergence,
la matrice exige que le total publié soit exactement égal au résultat
opérationnel augmenté des coûts et charges, ou à la marge brute augmentée
du coût des ventes. Si les deux contrôles existent, ils doivent concorder.
La croissance nécessite alors le total consolidé pour les deux périodes.

En l’absence de résultat net part du groupe, le résultat consolidé diminué
de la part minoritaire doit correspondre exactement au résultat attribuable
aux actions ordinaires. Ces contrôles utilisent le même dépôt, la même
période et des montants en USD. Les concepts et dates sont conservés dans
le champ privé `reconciliations`. Cette analyse à la date d’acceptation
reste exclue du calcul des ordres et de la preuve de réception historique.
