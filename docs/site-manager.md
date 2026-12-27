# Organize your sites

Open **File → Site Manager** with **Ctrl+S**. To change the desktop language, choose **View → Français** or press **Ctrl+Shift+L** outside a dialog. MiFTP remembers the choice after restart.

- Choose **New site** and enter a name, a host and the connection details. The **Folder** field in the header groups saved profiles. Enter `Work/Clients` to create nested groups, or leave it blank to keep the site at the top level. This field has no effect on local or remote file paths.
- Open a folder by clicking its name. The up arrow beside the folder name returns to the parent. A new site starts in the current folder. To move a site, edit its **Folder** field and save. Empty groups disappear automatically.
- Press **Ctrl+F** to search all folders by name, folder path, host, user, port or protocol. Use **↑** and **↓** to preview results. **Enter** opens the highlighted folder or loads the site for editing. Press **Esc** in the search field to return to your previous selection or unfinished edits. Clear the filter with **×**.
- Select **☆ Favorite** on a profile and save. **★ Favorites** narrows the list across folders and can be combined with search. Favorites appear first among the ten shortcuts in **File** and in the Quickconnect dropdown.
- In the profile editor, **Ctrl+S** saves and **Enter** saves and connects. **Duplicate** starts a separate profile without copying passwords, keyring access or the favorite flag. **Remove** asks for a second click. Removing a saved profile leaves local and remote files alone.

**Import…** previews changes before merging. **Export…** can write all profiles or the selected site to a new file. Use a `.json` filename for MiFTP JSON or `.xml` for FileZilla XML. Both keep nested folders. Use JSON to keep favorites, proxy settings, SSH agent preferences, trust settings and per-site transfer limits. Exports exclude passwords and keyring access. Review imported hosts and key paths before connecting.

## Organiser vos sites

Ouvrez **Fichier → Gestionnaire de sites** avec **Ctrl+S**. Pour activer le français, choisissez **View → Français** ou appuyez sur **Ctrl+Maj+L** en dehors des boîtes de dialogue. **Affichage → English** rétablit l’anglais. MiFTP conserve ce choix au redémarrage.

- Cliquez sur **Nouveau site** et indiquez le nom, l’hôte et les paramètres de connexion. Le champ **Dossier** en haut regroupe les profils. Saisissez `Travail/Clients` pour créer des sous-dossiers ou laissez ce champ vide pour conserver le site à la racine. Les chemins locaux et distants restent inchangés.
- Cliquez sur un dossier pour l’ouvrir. La flèche à côté du nom permet de remonter d’un niveau. Un nouveau site est créé dans le dossier courant. Pour déplacer un site, modifiez son champ **Dossier** et enregistrez. Les groupes vides disparaissent automatiquement.
- **Ctrl+F** recherche dans tous les dossiers par nom, dossier, hôte, identifiant, port ou protocole. Parcourez les résultats avec **↑** et **↓**. **Entrée** ouvre le dossier ou affiche le profil à modifier. Dans le champ de recherche, **Échap** rétablit la sélection précédente ou la fiche en cours de modification. **×** efface la recherche.
- Cliquez sur **☆ Favori**, puis enregistrez. Le filtre **★ Favoris** s’applique à tous les dossiers et se combine avec la recherche. Les favoris figurent en tête des dix raccourcis du menu **Fichier** et de la liste de connexion rapide.
- Dans la fiche du site, **Ctrl+S** enregistre et **Entrée** enregistre puis ouvre la connexion. **Dupliquer** crée une copie sans mot de passe, accès au trousseau ni statut de favori. **Supprimer** demande confirmation et conserve les fichiers locaux et distants.

**Importer…** affiche un aperçu avant la fusion. **Exporter…** écrit tous les profils ou le site sélectionné dans un nouveau fichier. Utilisez l’extension `.json` pour le format JSON MiFTP ou `.xml` pour le format XML FileZilla. Les deux conservent l’arborescence des dossiers. Choisissez JSON pour conserver les favoris, le proxy, l’agent SSH, les paramètres de confiance et les limites par site. Les mots de passe et l’accès au trousseau sont exclus. Vérifiez les hôtes et les chemins des clés avant de vous connecter à un site importé.
