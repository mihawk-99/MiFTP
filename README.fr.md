<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <a href="https://github.com/anomalyco/blood"><img src="docs/artwork/badges/blood.svg" alt="Langage de programmation — Blood"></a>
  <a href="docs/linux.md#build-and-install"><img src="docs/artwork/badges/platform.svg" alt="Plateforme — Linux"></a>
  <a href="#votre-premier-transfert"><img src="docs/artwork/badges/controls.svg" alt="Commandes — Glisser-déposer"></a>
  <a href="#la-file-de-transfert"><img src="docs/artwork/badges/transfers.svg" alt="De 1 à 128 fichiers à la fois"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="Licence — GNU GPL version 3 uniquement"></a>
</p>

<p align="center">
  <strong>Un client FTP, FTPS et SFTP libre et gratuit pour Linux</strong><br>
  Créé par <a href="https://github.com/mihawk-99">mihawk-99</a> &nbsp;·&nbsp; <a href="https://x.com/Mihawk9_9">@Mihawk9_9 sur X</a>
</p>

<p align="center">
  <a href="README.md" lang="en">English</a> &nbsp;·&nbsp;
  <a href="docs/linux.md#build-and-install">Installation</a> &nbsp;·&nbsp;
  <a href="#votre-premier-transfert">Premier transfert</a> &nbsp;·&nbsp;
  <a href="#la-file-de-transfert">File de transfert</a> &nbsp;·&nbsp;
  <a href="#questions-fréquentes">Questions fréquentes</a>
</p>

MiFTP affiche **votre ordinateur à gauche** et **le serveur à droite**. Faites glisser un fichier ou un dossier d’un côté à l’autre pour le copier. Dans l’exemple ci-dessous, déposez `backup.zip` dans **Downloads** pour en enregistrer une copie sur votre ordinateur. L’original reste sur le serveur.

<a href="docs/sol-fr.png">
  <img src="docs/sol-fr.png" width="100%" alt="MiFTP affiche le dossier Downloads à gauche, le fichier backup.zip sur le serveur à droite et la file de transfert en bas.">
</a>

<p align="center">
  <a href="docs/sol-fr.png">Bleu Sol</a> &nbsp;·&nbsp;
  <a href="docs/classic-fr.png">Thème clair</a> &nbsp;·&nbsp;
  <a href="docs/progress-fr.png">Transferts en cours</a>
</p>

## Votre premier transfert

Suivez le [guide d’installation sous Linux](docs/linux.md#build-and-install) en anglais, puis ouvrez **MiFTP** dans le menu des applications. Pour passer au français, choisissez **View → Français** ou appuyez sur <kbd>Ctrl</kbd> + <kbd>Maj</kbd> + <kbd>L</kbd>.

1. **Connectez-vous.** Sélectionnez **FTP**, **FTPS** ou **SFTP** dans le menu à droite de **Connexion**. Entrez l’adresse du serveur, vos identifiants et le port fournis par votre hébergeur. Cliquez sur **Connexion**. [Aide à la connexion](docs/desktop.md#connect)
2. **Ouvrez un dossier de chaque côté.** Double-cliquez sur un dossier sous **Site local** pour parcourir votre ordinateur et sous **Site distant** pour parcourir le serveur.
3. **Faites glisser un fichier ou un dossier.** De gauche à droite, vous l’envoyez au serveur. De droite à gauche, vous le téléchargez sur votre ordinateur. Les copies terminées figurent sous **Transferts réussis**.

> [!TIP]
> MiFTP mémorise votre dernière connexion. Cliquez sur **Connexion** et saisissez votre mot de passe si MiFTP vous le demande. Pour enregistrer plusieurs serveurs, ouvrez [Gestionnaire de sites](docs/manager-fr.png) avec <kbd>Ctrl</kbd> + <kbd>S</kbd>.

## La file de transfert

Vous pouvez continuer à parcourir vos dossiers pendant la copie. En bas de la fenêtre, la file indique [la progression et la vitesse de chaque transfert](docs/progress-fr.png).

| Action | Marche à suivre |
|---|---|
| Copier plusieurs fichiers | Cliquez en maintenant <kbd>Ctrl</kbd> pour choisir des fichiers ou <kbd>Maj</kbd> pour sélectionner une série. Faites glisser la sélection. |
| Sélectionner une série à la souris | Faites glisser la souris vers le bas dans la colonne **Taille**. Ensuite, faites glisser un des **noms de fichier** sélectionnés vers l’autre volet. |
| Trouver un fichier | Cliquez dans la liste puis tapez les premières lettres du nom. Répétez la même lettre pour passer au résultat suivant. |
| Retrouver un transfert | Tapez une partie du nom dans [Rechercher](docs/queue-filter-fr.png). |
| Suspendre un seul fichier | Cliquez sur le bouton pause de sa ligne. Si vous transférez un dossier, [dépliez-le](docs/child-controls-fr.png) d’abord. Les autres copies continuent. |
| Reprendre après la fermeture | Rouvrez MiFTP et reconnectez-vous au même compte. |
| Relancer les transferts échoués | Dans **Échecs**, cliquez sur **Réessayer**. |

**Des milliers de petits fichiers à copier ?** Par défaut, MiFTP copie jusqu’à 16 fichiers à la fois. Avant de lancer la copie, connectez-vous et ouvrez **Transfert → [Paramètres de transfert](docs/settings-fr.png)**. Choisissez **[Optimiser les réglages](docs/desktop.md#find-optimized-settings)** ou réglez **Nombre maximal de transferts simultanés** entre 1 et 128.

**Les noms sont trop longs ?** Faites glisser la barre centrale pour élargir un volet. Double-cliquez sur la barre pour égaliser les deux volets. Survolez un nom abrégé pour le lire en entier.

## Planifier une copie

Pour lancer une copie plus tard, sélectionnez les fichiers et appuyez sur <kbd>Ctrl</kbd> + <kbd>J</kbd>. [Choisissez une heure ou un délai](docs/schedule-fr.png), puis cliquez sur **Planifier**.

Pour copier régulièrement les nouveautés, ouvrez les deux dossiers et choisissez **Transfert → [Synchronisation périodique…](docs/repeat-fr.png)**. Sélectionnez le sens et la fréquence, laissez **Nouveaux** activé pour conserver les fichiers existants, puis cliquez sur **Enregistrer et lancer**.

Gardez MiFTP ouvert avec le serveur connecté dans l’onglet actif. Pour vérifier les différences avant de copier, ouvrez [la comparaison des dossiers](docs/synchronize-fr.png) avec <kbd>Ctrl</kbd> + <kbd>Maj</kbd> + <kbd>S</kbd>.

## Questions fréquentes

<details>
<summary><strong>Et si le fichier existe déjà ?</strong></summary>

Choisissez **Garder les deux** pour numéroter la nouvelle copie et conserver les deux versions. **Ignorer les existants** laisse la copie en place. Choisissez **Remplacer** uniquement si vous souhaitez écraser le fichier.

</details>

<details>
<summary><strong>Puis-je importer mes sites FileZilla ?</strong></summary>

Oui. Dans **Gestionnaire de sites → Importer…**, choisissez votre fichier XML FileZilla et [vérifiez la liste](docs/import-sites-fr.png). MiFTP n’importe pas les mots de passe. [Voir les connexions prises en charge](docs/desktop.md#import-and-export-sites).

</details>

<details>
<summary><strong>Puis-je glisser des fichiers dans Dolphin ?</strong></summary>

Oui. Faites glisser les fichiers depuis **Site distant** vers un dossier local dans Dolphin. Pour un autre gestionnaire de fichiers, faites un clic droit sur la sélection, choisissez **Préparer la copie locale** et attendez le message **Copie locale prête** avant de la faire glisser.

</details>

<details>
<summary><strong>Pourquoi la connexion échoue-t-elle ?</strong></summary>

Vérifiez l’adresse du serveur, le port et le type de connexion indiqués par votre hébergeur ou votre administrateur. Consultez les messages au-dessus des dossiers pour connaître la cause de l’échec. [Vérifier les réglages de connexion](docs/desktop.md#connect).

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md">Guide en anglais</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Signaler un problème</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Illustrations</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a>
</p>
