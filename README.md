# Relais

Deux parcours WhatsApp en français. PIOLET transforme une demande de matériaux en réservation. Le cabinet transmet au bon destinataire une ordonnance déjà préparée et autorisée. Les deux utilisent le même point d’entrée WhatsApp et des règles métier distinctes.

**État de la livraison** — Les deux exercices ont été testés sur WhatsApp, l’un après l’autre avec le même numéro de test Meta. PIOLET a confirmé une commande de 74,00 € après modification du devis. Le cabinet a refusé le bilan P02, envoyé une seule fois l’ordonnance fictive P01 et bloqué le doublon. Le simulateur permet de rejouer les deux parcours hors ligne. [Résultats et protocole de test](docs/whatsapp.md).

## Essayer les deux parcours

Depuis la racine du dépôt, avec Python 3.12 et [uv](https://docs.astral.sh/uv/).

```sh
uv sync --frozen --python 3.12
.venv/bin/python -m app.setup
.venv/bin/uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8789 --no-access-log
```

Ouvrir [Relais](http://127.0.0.1:8789) et choisir **Jouer le scénario** dans chaque onglet. Le bouton de réinitialisation crée une session indépendante. La démonstration appelle les mêmes fonctions de calcul, de réservation et de contrôle des documents que le webhook. Elle ne contacte aucun service externe.

### Chantier

![Conversation PIOLET, schéma des découpes et état du stock](docs/chantier.png)

| Message à essayer | Résultat attendu |
| --- | --- |
| Il me faut sept mètres carrés de plaques standard. | Le premier devis couvre 9 m² avec 3 plaques pour 27,60 €. Les hachures indiquent les 2 m² en surplus. |
| Non, finalement cinq plaques hydrofuges grand format. | Le devis 2 remplace le premier. Le total passe à 74,00 €. |
| Je valide le devis 1. | Le devis périmé est refusé. Les 12 plaques HYD sont toujours disponibles. |
| Je valide le devis 2. | Une seule réservation est enregistrée. Il reste 7 plaques HYD. |
| Je valide le devis 2. | Une seconde confirmation laisse le stock inchangé. |

La page ouvre le premier devis. Pour tester une autre demande, réinitialiser puis saisir « cinq plaques hydrofuges » et choisir « Compact ». Le devis passe à 44,50 €. « Annuler » clôt la demande en cours. « 5 plaques standard et 3 hydrofuges grand format » donne un seul devis de 90,40 €. L’icône d’impression permet de conserver un devis.

### Cabinet médical

![Vérification du destinataire, envoi autorisé et blocage du doublon](docs/cabinet.png)

Sélectionner **P01**, puis envoyer le bilan P02. Le cabinet refuse l’envoi sans révéler l’identité attendue. Envoyer ensuite le bilan P01 et ouvrir l’ordonnance dans la conversation. Renvoyer le même bilan pour vérifier le blocage du doublon. Le patient P02 dispose de sa propre autorisation.

Le cabinet accepte uniquement le format des PDF fictifs de l’exercice, sur une page, avec du texte extractible. Les scans, fichiers chiffrés, documents composites et fichiers de plus de 2 Mio sont refusés. Aucun diagnostic, aucune génération d’ordonnance. Ce prototype est réservé aux données fictives.

## Où lire le code

| Élément | Emplacement |
| --- | --- |
| Réception et signature des notifications, médias et réponses Meta | [main.py](app/main.py), [whatsapp.py](app/whatsapp.py) |
| File persistante, dédoublonnage et transactions | [dispatch.py](app/dispatch.py), [db.py](app/db.py) |
| Catalogue, devis, confirmations et stock | [sales.py](app/sales.py) |
| Compréhension du français, transcription et extraction structurée | [language.py](app/language.py), [voice.py](app/voice.py), [intelligence.py](app/intelligence.py) |
| Autorisations, PDF et paramétrage du cabinet | [care.py](app/care.py), [configuration exemple](config/clinic.example.json), [PDF fictifs](fixtures/) |
| Simulateur et interface | [demo.py](app/demo.py), [app/static](app/static/) |
| Déploiement et intégration continue | [Dockerfile](Dockerfile), [Google Cloud avec Terraform](infra/main.tf), [GitHub Actions](.github/workflows/ci.yml) |
| Validation et mise en service | [tests](tests/), [guide WhatsApp](docs/whatsapp.md) |

## Décisions techniques

**Un devis, un total.** Un message peut réunir plusieurs références si chacune a sa quantité. Une référence inconnue ou une liste ambiguë appelle une question plutôt qu’un devis. Les dates de livraison courantes ne sont pas lues comme des quantités, et le devis précise qu’elles ne sont pas incluses. Les quantités exprimées en surface sont arrondies au nombre entier supérieur avec `Decimal`. Les montants sont en centimes. Une correction invalide le devis précédent, même si le nouveau format reste à préciser. Seule la validation explicite du numéro actif transforme le devis en commande. Le stock est alors décrémenté dans la même transaction, à condition d’être encore suffisant pour toutes les références.

**Une place limitée pour le modèle.** Les demandes usuelles, les confirmations et les annulations sont traitées en français par des règles locales. En mode WhatsApp, le modèle facultatif peut proposer une référence, une quantité et une unité en cas de formulation inhabituelle. Les décisions de prix, de réservation et de destinataire restent dans le code. La dictée locale et le service distant sont décrits dans le [guide](docs/whatsapp.md).

**Une autorisation par envoi.** Le numéro de l’expéditeur sélectionne le dossier. Le titre et l’identifiant du bilan doivent correspondre à ce dossier. Le service vérifie aussi le contenu et l’empreinte du fichier autorisé. Une contrainte d’unicité empêche deux demandes concurrentes de consommer la même autorisation. Avant le transfert vers Meta, le service relit l’autorisation et le PDF. Aucun document du cabinet n’est communiqué au modèle.

**Une reprise prudente.** Le webhook vérifie la signature, filtre le numéro destinataire et enregistre chaque identifiant de message une fois. Le traitement suit l’ordre d’arrivée. La transaction qui modifie le stock ou consomme l’autorisation prépare aussi la réponse. Les messages en attente sont chiffrés, les PDF restent hors de la file. Après une réponse incertaine de Meta, une vérification humaine est nécessaire pour éviter un second envoi. Le système privilégie cette garantie à la relance automatique.

## Vérifications effectuées

Les commandes de démarrage ci-dessus, le formatage, les tests et la construction du conteneur ont été vérifiés en local. Avec PostgreSQL 18 et SQLite, 133 tests sont passés et la couverture des instructions Python a atteint 97,9 %. La suite ordinaire utilise SQLite. Pour inclure les cas PostgreSQL, fournir `TEST_POSTGRES_URL` vers une base **jetable** au format `postgresql+psycopg://...` avant de lancer pytest. Les tests créent des schémas temporaires.

```sh
.venv/bin/ruff check
.venv/bin/ruff format --check
.venv/bin/pytest -q --cov=app --cov-report=term-missing --cov-fail-under=90
docker build -t predylics-relais:local .
```

Les scénarios de navigateur ont été joués sous Chrome sur ordinateur et à des largeurs mobiles. Un test local avec trois notes synthétiques en français au format Ogg/Opus a couvert le premier devis, sa modification et sa confirmation. Un microphone simulé a également servi à tester la dictée WebM. Le conteneur standard exécute la démonstration textuelle sans le modèle vocal local.

Pour lancer soi-même le conteneur sur un port libre, utiliser par exemple `docker run --rm -p 127.0.0.1:8789:8080 predylics-relais:local`. Les données SQLite du conteneur sont temporaires sans volume monté sous `/data`.

## Infrastructure et intégration continue

Le contrôle local de [main.tf](infra/main.tf) a utilisé Terraform 1.13.5 en conteneur avec `terraform fmt -check`, `terraform init -backend=false` et `terraform validate`. Aucun déploiement Google Cloud n’a été exécuté.

Le [workflow](.github/workflows/ci.yml) est prévu pour les demandes de fusion, les envois sur `main` et les déclenchements manuels. Les tests Python avec PostgreSQL et la validation Terraform s’exécutent en parallèle. L’image n’est construite que si les deux réussissent. Un échec du contrôle de santé arrête le pipeline. Les [résultats des exécutions](https://github.com/theChefEngineer/predylics/actions/workflows/ci.yml) sont consultables dans GitHub Actions. Le workflow ne publie aucune image.

Pour un déploiement ultérieur, renseigner `project_id`, `region` et `image`. Le service Cloud Run de démonstration est interne par défaut. L’option `live=true` ouvre le webhook, maintient une instance avec CPU disponible et relie son compte de service aux secrets nécessaires. Ce mode peut générer des frais. Il suppose une image déjà publiée, une base PostgreSQL persistante accessible, deux numéros distincts et les secrets décrits dans le [guide de configuration](docs/whatsapp.md#google-cloud).
