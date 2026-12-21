# Tester sur un numéro WhatsApp

## Résultats sur WhatsApp

### Chantier PIOLET

Le numéro de test de Meta a été relié à PIOLET via un tunnel HTTPS temporaire. Seul le champ `messages` était actif. Meta a vérifié l’URL de rappel. Le serveur a vérifié la signature de la notification envoyée depuis le tableau de bord. Un seul contact était autorisé. Le cabinet et les appels OpenAI étaient désactivés.

| Étape essayée dans le même fil | Résultat observé |
| --- | --- |
| Demande de 7 m² de plaques standard | Le téléphone a reçu le devis 1 de 27,60 €. Trois plaques couvrent 9 m². Les 40 plaques standard restent disponibles. |
| Correction vers cinq plaques hydrofuges grand format | Le devis 2 de 74,00 € remplace le devis 1. Les 12 plaques HYD sont encore disponibles. |
| Demande de confirmation supplémentaire | La réservation reste en attente. Le stock ne change pas. |
| Validation du devis 2 | Le client a reçu la confirmation sur son téléphone. Une seule réservation de cinq plaques HYD ramène le stock à 7. Les stocks STD et MINI restent à 40 et 20. |

La transcription locale a aussi été testée avec des notes vocales synthétiques.

### Cabinet médical

Le même numéro de test a ensuite servi au cabinet. Tous les messages de PIOLET avaient été traités avant le changement de parcours. Le cabinet utilisait une base distincte et un seul expéditeur associé au dossier fictif P01. Seuls les PDF de l’exercice ont été utilisés.

| Document reçu dans le fil WhatsApp | Résultat observé |
| --- | --- |
| `bilan-P02.pdf` | Le cabinet a refusé le bilan sans transmettre de PDF ni indiquer l’identité attendue. |
| `bilan-P01.pdf` | Le téléphone a reçu `ordonnance.pdf`. Le serveur a vérifié le fichier autorisé pour P01 avant son envoi. |
| `bilan-P01.pdf` envoyé une seconde fois | Le cabinet a indiqué que la demande était déjà prise en compte. Aucun second PDF n’a été envoyé. |

Une seule autorisation a été consommée. La base du cabinet n’a enregistré aucun devis et le stock de PIOLET est resté inchangé. Le parcours positif pour P02 a été testé en simulation. Cette démonstration utilise exclusivement des données fictives.

## Reproduire la démonstration

Les étapes suivantes décrivent la configuration à reproduire avec vos propres identifiants. Le tunnel de test et le jeton temporaire sont à renouveler pour une nouvelle session.

## 1. Obtenir un numéro de test

1. Depuis le [tableau de bord Meta](https://developers.facebook.com/apps/), créer une application et sélectionner **Connect with customers through WhatsApp**.
2. Ouvrir les tests de l’API dans le cas d’utilisation WhatsApp. Choisir uniquement le compte de messagerie de test lors de l’autorisation. Ajouter le téléphone de démonstration aux destinataires autorisés et effectuer la vérification demandée par Meta.
3. Relever le **Phone number ID** du numéro émetteur de test, son jeton d’accès et l’App Secret de l’application. L’identifiant du numéro est différent du numéro de téléphone affiché et de l’identifiant du compte WhatsApp Business.

Le [guide officiel de démarrage](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started) détaille les prérequis, la création du compte et les premiers échanges.

## 2. Régler le service

Depuis la racine, `.venv/bin/python -m app.setup` crée un fichier `.env` privé et génère les valeurs de `WA_VERIFY_TOKEN` et `QUEUE_KEY`. Un fichier existant est conservé. Ne jamais communiquer les clés dans un dépôt ou une capture. Conserver la clé de file entre redémarrages, car elle sert aussi à pseudonymiser les clients PIOLET.

| Variable | Valeur |
| --- | --- |
| `MODE` | `whatsapp` pour activer le webhook et désactiver les routes de simulation |
| `WA_APP_SECRET` | Secret de l’application Meta, utilisé pour vérifier la signature du corps brut |
| `WA_ACCESS_TOKEN` | Jeton Meta valide pour les numéros utilisés |
| `WA_VERIFY_TOKEN` | Valeur générée localement à recopier dans le formulaire de vérification du webhook |
| `WA_GRAPH_VERSION` | `v25.0` par défaut, [versions de Graph API](https://developers.facebook.com/docs/graph-api/changelog/versions) |
| `WA_SALES_PHONE_ID` | Identifiant du numéro PIOLET, vide pendant un test du cabinet seul |
| `WA_TEST_RECIPIENT` | Pour un essai privé, renseigner l’identifiant WhatsApp exact du seul contact autorisé (chiffres, indicatif inclus, sans +). Les autres messages sont ignorés dès la réception. Le contrôle est répété avant traitement et envoi. Une valeur vide désactive cette restriction. |
| `CLINIC_CONFIG` | `config/clinic.json` pour activer le cabinet, vide pour tester PIOLET seul |
| `DATABASE_URL` | `sqlite:///predylics.sqlite` en local ou URL PostgreSQL persistante avec le pilote `postgresql+psycopg` |

**Avec un seul numéro**, tester PIOLET en premier. Vérifier que la file ne contient plus de traitement en attente avant de changer de parcours. Conserver les enregistrements pour le dédoublonnage. Effacer la valeur de `WA_SALES_PHONE_ID`, mettre le même identifiant dans le fichier du cabinet, renseigner `CLINIC_CONFIG` puis redémarrer. Avec deux numéros, activer les deux parcours simultanément. Le démarrage refuse un identifiant partagé afin d’éviter qu’un message du cabinet soit traité comme une commande.

### Voix et demandes inhabituelles

- **Voix locale** — Installer FFmpeg et `whisper-cli` de whisper.cpp, puis indiquer dans `LOCAL_WHISPER_MODEL` le chemin absolu d’un modèle multilingue compatible. Le script de préparation détecte `~/.cache/whisper/ggml-small.bin` si les deux exécutables sont disponibles. La transcription se fait en français, avec une limite de 30 secondes et 8 Mio par note. Un fichier WAV temporaire est effacé après usage. Le simulateur propose le microphone uniquement si cette configuration locale est disponible. La dictée y reste modifiable avant envoi.
- **Voix distante** — En mode WhatsApp, si le modèle local est absent de la configuration, une clé `OPENAI_API_KEY` permet d’utiliser [l’API de transcription](https://developers.openai.com/api/docs/guides/speech-to-text/). `TRANSCRIPTION_MODEL` est configurable. En l’absence de moteur, PIOLET demande de reformuler par écrit.
- **Texte** — En mode WhatsApp, une clé OpenAI active aussi l’extraction facultative des demandes inhabituelles par [sortie structurée](https://developers.openai.com/api/docs/guides/structured-outputs/) avec `TEXT_MODEL`. Le modèle reçoit le texte concerné sans numéro de téléphone ajouté par l’application. En cas d’échec, les règles locales continuent à fonctionner. Les appels distants peuvent être facturés.

## 3. Préparer les deux dossiers fictifs

Copier `config/clinic.example.json` vers `config/clinic.json` en conservant le premier fichier pour le simulateur. Dans la copie, remplacer `phone_number_id` par l’identifiant du numéro du médecin. Remplacer les clés de `patients` par les identifiants WhatsApp des expéditeurs de test, au format international sans signe +. Avec un seul expéditeur, garder une seule entrée.

Chaque entrée relie l’expéditeur à un identifiant patient, un identifiant d’autorisation unique, un PDF et son empreinte SHA-256. Le chemin du fichier est relatif au répertoire de la configuration. Pour préparer une nouvelle autorisation après accord du médecin, utiliser la commande suivante.

```sh
.venv/bin/python -m app.care approve P01 fixtures/ordonnance-P01.pdf --clinic config/clinic.json
```

La commande vérifie l’ordonnance et affiche l’objet JSON à mettre sous la clé de l’expéditeur. Elle ne modifie aucun fichier. Installer ce nouvel objet permet **un nouvel envoi**, même si le contenu du PDF est identique. Pour révoquer une autorisation, retirer son entrée. Le service relit les dossiers à chaque demande. Un changement du numéro du médecin nécessite un redémarrage.

## 4. Brancher le webhook et effectuer la recette

Démarrer un seul processus avec la commande du [README](../README.md). Pour conserver le simulateur pendant l’essai, garder `MODE=demo` dans le fichier et lancer un second processus sur un port différent avec les autres valeurs renseignées.

```sh
MODE=whatsapp .venv/bin/uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8790 --no-access-log
```

1. Rendre uniquement le service WhatsApp accessible via une URL HTTPS stable ou un tunnel de test approuvé. En local, avant de filtrer les routes publiques, vérifier que `/health` renvoie `"mode":"whatsapp"`. Ne pas exposer le simulateur.
2. Dans le tableau de bord Meta, indiquer l’URL HTTPS suivie de `/webhook` et la valeur de `WA_VERIFY_TOKEN`. Vérifier et enregistrer. Pour cette démonstration, conserver uniquement le champ `messages`. Vérifier aussi [l’abonnement de l’application au compte de test](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/subscribed_apps/). Utiliser `GET /{WABA_ID}/subscribed_apps`, puis `POST /{WABA_ID}/subscribed_apps` si l’application est absente, avec le jeton du compte de test. Vérifier une seconde fois avec `GET`. Le serveur valide [la signature Meta](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/) sur les notifications POST.
3. Depuis le téléphone autorisé, tester les trois messages du chantier, dont une note vocale. Essayer de confirmer le devis 1 après la correction. Vérifier le refus puis confirmer le devis 2. Envoyer « Catalogue » pour contrôler le stock.
4. Dans la conversation du cabinet, envoyer les PDF comme documents. Pour P01, essayer le bilan P02, puis deux fois le bilan P01. Vérifier la réception d’un seul document correspondant à P01. Si un second expéditeur est configuré, refaire le test avec son propre dossier.
5. Contrôler la réception effective sur le téléphone. Consigner le résultat de la recette avant remise. Les horodatages et identifiants des tests doivent rester privés. À la fin de la session, retirer l’URL de rappel temporaire dans Meta avant de fermer le tunnel.

## En cas d’incident

La file `whatsapp_jobs` distingue les messages reçus, les réponses préparées et les tentatives de transmission. Cette requête agrège les états sans afficher de contenu ni de numéro.

```sql
SELECT stage, event, count(*) FROM whatsapp_jobs GROUP BY stage, event;
```

`accepted` indique l’acceptation par l’API Meta. Seul un contrôle sur le téléphone confirme ici la réception finale. Les accusés de lecture et les notifications de statut ne sont pas suivis. Une réponse incertaine, une autorisation révoquée ou une interruption pendant l’envoi conduisent à `review`. Les contenus chiffrés en attente de plus d’une heure sont écartés à la reprise. Ne pas réautoriser un document avant de vérifier ce qui a été reçu. Une réservation reste acquise si la transmission de sa confirmation échoue.

## Google Cloud

L’[esquisse Terraform](../infra/main.tf) associe le service Cloud Run à une identité dédiée et lui donne accès aux seuls secrets référencés. Pour le profil WhatsApp, préparer les secrets `predylics-database-url`, `predylics-wa-sales-phone-id`, `predylics-wa-access-token`, `predylics-wa-verify-token`, `predylics-wa-app-secret`, `predylics-queue-key` et `predylics-openai-api-key`. Le paramètre `secret_versions` associe chaque nom de variable d’environnement à une version, avec la version 1 par défaut. Le secret `predylics-clinic-config` est monté sous `/app/clinic/clinic.json` avec la dernière version, ce qui conserve les chemins relatifs vers les quatre documents fictifs.

La création de la base, la publication de l’image, la création des secrets et l’activation des API Google Cloud sont des prérequis externes à cette esquisse. Le profil actif expose un service HTTPS et maintient une instance en fonctionnement pour la file, avec un coût potentiel. L’image fournie n’embarque pas FFmpeg ni Whisper. Le profil actif proposé utilise la transcription distante.
