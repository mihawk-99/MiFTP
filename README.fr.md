<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <strong>Un client FTP, FTPS et SFTP libre et gratuit pour votre ordinateur</strong><br>
  Gérez plusieurs serveurs, copiez des dossiers entiers et reprenez vos transferts interrompus.
</p>

<p align="center">
  <a href="https://github.com/anomalyco/blood"><img src="docs/artwork/badges/blood.svg" alt="Développé en Blood"></a>
  <a href="#votre-premier-transfert"><img src="docs/artwork/badges/controls.svg" alt="Glisser-déposer"></a>
  <a href="#la-file-de-transfert"><img src="docs/artwork/badges/transfers.svg" alt="De 1 à 128 transferts simultanés"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="GNU GPL version 3 uniquement"></a>
</p>

<p align="center">
  <a href="https://github.com/mihawk-99/MiFTP/releases"><strong>Télécharger&nbsp;MiFTP</strong></a> &nbsp;·&nbsp;
  <a href="docs/packaging.md#choose-your-download">Choisir&nbsp;son&nbsp;fichier&nbsp;(EN)</a> &nbsp;·&nbsp;
  <a href="#votre-premier-transfert">Démarrage&nbsp;rapide</a> &nbsp;·&nbsp;
  <a href="docs/desktop.md">Guide&nbsp;(EN)</a> &nbsp;·&nbsp;
  <a href="docs/benchmarks.md">Performances</a> &nbsp;·&nbsp;
  <a href="README.md" lang="en">English</a> &nbsp;·&nbsp;
  <a href="README.es.md" lang="es">Español</a>
</p>

<a href="docs/progress-fr.png">
  <img src="docs/progress-fr.png" width="100%" alt="Envoi d’une sauvegarde avec MiFTP. L’ordinateur est à gauche et le serveur à droite. La file affiche la vitesse et le temps restant pour chacun des trois fichiers en cours de transfert.">
</a>

<p align="center">
  <a href="docs/sol-fr.png">Bleu&nbsp;Sol</a> &nbsp;·&nbsp;
  <a href="docs/classic-fr.png">Thème&nbsp;clair</a> &nbsp;·&nbsp;
  <a href="docs/manager-fr.png">Gestionnaire&nbsp;de&nbsp;sites</a> &nbsp;·&nbsp;
  <a href="docs/synchronize-fr.png">Comparaison&nbsp;de&nbsp;dossiers</a> &nbsp;·&nbsp;
  <a href="docs/server-transfers-fr.png">Transferts&nbsp;entre&nbsp;serveurs</a> &nbsp;·&nbsp;
  <a href="docs/file-rules-fr.png">Règles&nbsp;de&nbsp;transfert</a>
</p>

## Votre premier transfert

MiFTP affiche **votre ordinateur à gauche** et **le serveur à droite**. Vous pouvez parcourir les deux volets pendant les transferts. Pour passer au français, choisissez **View → Français** ou appuyez sur <kbd>Ctrl</kbd> + <kbd>Maj</kbd> + <kbd>L</kbd>.

1. **Connectez-vous au serveur.** Choisissez FTP, FTPS ou SFTP à côté de **Connexion**. Saisissez l’adresse, le port et les identifiants fournis par votre hébergeur, puis cliquez sur **Connexion**.
2. **Ouvrez vos dossiers.** Choisissez un dossier sous **Site local** et un autre sous **Site distant**. Maintenez <kbd>Ctrl</kbd> pour sélectionner plusieurs fichiers ou <kbd>Maj</kbd> pour en sélectionner toute une série.
3. **Faites glisser votre sélection.** Vers la droite, vous envoyez les fichiers au serveur. Vers la gauche, vous les téléchargez. Vous pouvez aussi [faire glisser des fichiers depuis votre gestionnaire de fichiers](docs/desktop.md#move-copy-and-delete) vers **Site distant**. Les originaux restent en place. Si le nom existe déjà, choisissez [**Les deux**](docs/server-transfers-fr.png) pour ajouter un numéro au nom du fichier ou du dossier copié.

MiFTP mémorise votre dernière connexion réussie. Dans le [Gestionnaire de sites](docs/desktop.md#site-manager), enregistrez plusieurs serveurs, choisissez leurs dossiers de départ et ouvrez-les dans des [onglets distincts](docs/tabs.png).

Le menu **Affichage** permet de changer de langue ou d’activer la prise en charge des [lecteurs d’écran](docs/desktop.md#screen-readers).

Pour FTP et FTPS, ouvrez **Transfert → [Type de transfert](docs/desktop.md#transfer-type)** et choisissez **Binaire**, **Automatique** ou **ASCII**. Le mode Binaire, utilisé par défaut, préserve chaque octet. Le mode Automatique adapte les fins de ligne des fichiers texte courants.

## Copier entre deux serveurs

Ouvrez chaque serveur dans un onglet. Sélectionnez les fichiers sur le premier serveur, faites-les glisser sur l’autre onglet et choisissez **Copier**. MiFTP peut [transférer les fichiers directement entre deux serveurs FTP compatibles](docs/desktop.md#copy-between-servers) ou les faire transiter par votre ordinateur sans les enregistrer sur le disque. Les originaux restent en place.

Pour les gros fichiers texte et les connexions lentes, essayez la [compression](docs/desktop.md#compression) dans le Gestionnaire de sites. MiFTP l’utilise si le serveur la propose.

## La file de transfert

Suivez la progression, la vitesse et le temps restant pour chaque fichier. Les copies terminées apparaissent sous **Transferts réussis**.

| Objectif | Marche à suivre |
| --- | --- |
| Retrouver un fichier parmi des milliers | Saisissez une partie de son nom dans [Rechercher](docs/queue-filter-fr.png). |
| Suspendre un fichier sans arrêter les autres | [Dépliez son dossier](docs/child-controls-fr.png) et cliquez sur le bouton de pause de sa ligne. |
| Reprendre après une interruption | Rouvrez MiFTP et reconnectez-vous au même compte pour [retrouver les transferts inachevés](docs/desktop.md#recover-unfinished-transfers). |
| Relancer uniquement les transferts échoués | Ouvrez **Échecs** et choisissez **Réessayer**. |

### Envoi de grands dossiers

Par défaut, MiFTP autorise **16 transferts simultanés**. Dans **Transfert → [Paramètres de transfert](docs/settings-fr.png)**, choisissez une limite de 1 à 128. Une fois la connexion établie, [Optimiser les réglages](docs/desktop.md#find-optimized-settings) teste votre connexion et enregistre des réglages distincts pour les envois et les téléchargements.

Vous envoyez un gros fichier vers un serveur SFTP distant ? Avec **Transferts Turbo**, MiFTP peut envoyer plusieurs parties du fichier en parallèle. Lors d’un essai simulant une connexion à 1 Gbit/s avec un aller-retour de 100 ms, l’envoi de 1 Gio a pris **25 secondes**. [Voir les conditions du test et les résultats](docs/sftp-benchmarks.md)

> **Un million de fichiers en moins de dix minutes.** Lors de deux essais sur un serveur FTP local, MiFTP a envoyé un dossier d’un million de petits fichiers en **9 min 37 s** et en **9 min 30 s**. Chaque essai utilisait huit transferts simultanés et des fichiers de 1 Kio. Le test a ensuite vérifié chaque nom, chaque octet et chaque date de modification. [Méthode et résultats détaillés](docs/benchmarks.md#sustained-speed)

## Synchroniser des dossiers

[Comparez deux dossiers](docs/sync.md) avant la copie. Repérez les nouveaux fichiers, les modifications et les remplacements proposés. Choisissez **Nouveaux** pour conserver les copies existantes, ou [excluez des fichiers et des dossiers](docs/desktop.md#exclusion-filters) des transferts.

[Planifiez un transfert](docs/scheduling.md) pour plus tard ou configurez une [synchronisation périodique](docs/sync.md#repeat-a-sync). Gardez MiFTP ouvert et le serveur connecté dans l’onglet actif.

## Questions fréquentes

<details>
<summary><strong>Puis-je importer mes sites enregistrés ?</strong></summary>

Oui. Dans le **Gestionnaire de sites**, choisissez **Importer…** pour lire les profils de MiFTP, FileZilla, RustFXP et Total Commander ainsi que les fichiers FlashFXP en texte clair. [Cochez les sites à conserver](docs/import-sites-fr.png), puis choisissez **Importer**. MiFTP n’importe pas les mots de passe. [Guide d’importation et d’exportation](docs/desktop.md#import-and-export-sites)

</details>

<details>
<summary><strong>Que se passe-t-il si le fichier existe déjà ?</strong></summary>

Choisissez **Garder les deux** pour créer une copie numérotée ou **Ignorer les existants** pour conserver la copie en place. Choisissez **Remplacer** uniquement si vous souhaitez écraser le fichier. [Toutes les options en cas de conflit](docs/desktop.md#when-a-file-already-exists)

Vous faites souvent le même choix ? Dans **Paramètres de transfert → [Règles](docs/desktop.md#rules-for-existing-files)**, vous pouvez par exemple conserver les deux versions de vos photos et décider au cas par cas pour les autres fichiers.

</details>

<details>
<summary><strong>Comment vérifier que la copie est identique à l’original ?</strong></summary>

Activez **Vérifier le SHA-256** dans les [Paramètres de transfert](docs/desktop.md#transfer-settings). MiFTP compare le contenu des fichiers avant de mettre la copie en place. Si le serveur ne peut pas calculer la somme de contrôle, MiFTP relit le fichier distant, ce qui consomme davantage de bande passante.

</details>

<details>
<summary><strong>Comment utiliser une clé SSH ?</strong></summary>

Choisissez **SFTP** dans le Gestionnaire de sites. Sélectionnez une clé privée ou [utilisez votre agent SSH](docs/agent.png). Vérifiez l’empreinte du serveur auprès de votre hébergeur avant de l’accepter. [Guide de connexion](docs/desktop.md#connect)

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md#work-with-files">Raccourcis clavier</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Signaler un problème</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Illustrations</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a> &nbsp;·&nbsp; <a href="https://x.com/Mihawk9_9">@Mihawk9_9</a>
</p>
