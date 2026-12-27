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

<a href="docs/sol.png">
  <img src="docs/sol.png" width="100%" alt="MiFTP affiche le dossier Downloads à gauche, le fichier backup.zip sur le serveur à droite et la file de transfert en bas.">
</a>

<p align="center">
  <a href="docs/sol.png">Bleu Sol</a> &nbsp;·&nbsp;
  <a href="docs/classic.png">Thème clair</a> &nbsp;·&nbsp;
  <a href="docs/progress.png">Transferts en cours</a>
</p>

## Votre premier transfert

Suivez le [guide d’installation sous Linux](docs/linux.md#build-and-install) en anglais, puis ouvrez **MiFTP** dans le menu des applications. Les noms des boutons ci-dessous reprennent ceux de l’interface.

1. **Connectez-vous.** En FTP, saisissez l’adresse du serveur dans **Host**, indiquez vos identifiants et le port, puis cliquez sur **Quickconnect**. Pour [FTPS ou SFTP](docs/desktop.md#connect), choisissez le type de connexion dans **Site Manager**.
2. **Ouvrez un dossier de chaque côté.** Double-cliquez sur un dossier sous **Local site** pour parcourir votre ordinateur et sous **Remote site** pour parcourir le serveur.
3. **Faites glisser un fichier ou un dossier.** De gauche à droite, vous l’envoyez au serveur. De droite à gauche, vous le téléchargez sur votre ordinateur. Les copies terminées figurent sous **Successful transfers**.

> [!TIP]
> MiFTP mémorise votre dernière connexion. Cliquez sur **Quickconnect** et saisissez votre mot de passe si MiFTP vous le demande. Pour enregistrer plusieurs serveurs, ouvrez [Site Manager](docs/manager.png) avec <kbd>Ctrl</kbd> + <kbd>S</kbd>.

## La file de transfert

Vous pouvez continuer à parcourir vos dossiers pendant la copie. En bas de la fenêtre, la file indique [la progression et la vitesse de chaque transfert](docs/progress.png).

| Action | Marche à suivre |
|---|---|
| Copier plusieurs fichiers | Cliquez en maintenant <kbd>Ctrl</kbd> pour choisir des fichiers ou <kbd>Maj</kbd> pour sélectionner une série. Faites glisser la sélection. |
| Retrouver un transfert | Tapez une partie du nom dans [Search transfers](docs/queue-filter.png). |
| Suspendre un seul fichier | [Dépliez le dossier](docs/child-controls.png) et cliquez sur le bouton pause à côté du fichier. Les autres copies continuent. |
| Reprendre après la fermeture | Rouvrez MiFTP et reconnectez-vous au même compte. |
| Relancer les transferts échoués | Dans **Failed transfers**, cliquez sur **Retry all**. |

**Des milliers de petits fichiers à copier ?** Par défaut, MiFTP copie jusqu’à 16 fichiers à la fois. Avant de lancer la copie, connectez-vous et ouvrez **Transfer → [Transfer settings](docs/settings.png)**. Choisissez **[Find optimized settings](docs/desktop.md#find-optimized-settings)** ou réglez **Maximum simultaneous transfers** entre 1 et 128.

## Questions fréquentes

<details>
<summary><strong>Et si le fichier existe déjà ?</strong></summary>

Choisissez **Rename / keep both** pour numéroter la nouvelle copie et conserver les deux versions. **Skip existing** ignore le fichier. **Replace** remplace la version existante.

</details>

<details>
<summary><strong>Puis-je importer mes sites FileZilla ?</strong></summary>

Oui. Dans **Site Manager → Import**, choisissez votre fichier XML FileZilla et [vérifiez la liste](docs/import-sites.png). MiFTP n’importe pas les mots de passe. [Voir les connexions prises en charge](docs/desktop.md#import-and-export-sites).

</details>

<details>
<summary><strong>Puis-je glisser des fichiers dans Dolphin ?</strong></summary>

Oui. Faites glisser les fichiers depuis **Remote site** vers un dossier local dans Dolphin. Pour un autre gestionnaire de fichiers, faites un clic droit sur la sélection, choisissez **Prepare desktop copy** et attendez le message **Desktop copy ready** avant de la faire glisser.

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
