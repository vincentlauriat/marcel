# Feuille de route de Marcel

Mise à jour du 26 décembre 2026.

Marcel accompagne une personne qui n'a encore aucun outil de développement avec des agents : de l'idée d'application jusqu'à l'application en ligne. Chaque étape lui montre ce qui se passe et lui apprend une notion.

Le travail est suivi dans les [issues](https://github.com/vincentlauriat/marcel/issues). Chaque thème ci-dessous est un [milestone](https://github.com/vincentlauriat/marcel/milestones), sans date promise.

| Thème | Pour l'utilisateur | Priorité | État |
| --- | --- | --- | --- |
| Entretien et documents | Une idée devient sept documents cohérents | | Publié |
| Salle de contrôle | Suivre tout le déroulé dans le navigateur | | Publié (1.5.0) |
| Livre des spécifications | Lire les documents comme un livre, relus par un second agent | | Publié (1.6.0) |
| Fiabilité | Une salle de contrôle juste dans toutes les situations | P1 | À faire |
| Équipe et construction | Une petite équipe d'agents construit l'application | P1 | À faire |
| Mise en ligne | L'application tourne en ligne | P1 | À faire |
| Après la mise en ligne | D'autres technologies et les applications natives | P2 | Plus tard |

## Livre des spécifications

- [x] Essayer une session complète dans Claude Desktop ([#2](https://github.com/vincentlauriat/marcel/issues/2)).
- [x] Publier la version 1.6.0 ([#1](https://github.com/vincentlauriat/marcel/issues/1)).

## Fiabilité

- [ ] Vérifier l'installation depuis Cowork ([#3](https://github.com/vincentlauriat/marcel/issues/3)).
- [ ] Essayer une modification après la fin et une seconde session dans le même dossier ([#4](https://github.com/vincentlauriat/marcel/issues/4)).
- [ ] Distinguer les anciennes preuves quand une session reprend ([#5](https://github.com/vincentlauriat/marcel/issues/5)).
- [ ] Éviter le serveur de trop lors de deux démarrages simultanés ([#6](https://github.com/vincentlauriat/marcel/issues/6)).
- [ ] Reconnecter un onglet ouvert avant une mise à jour ([#7](https://github.com/vincentlauriat/marcel/issues/7)).
- [ ] Ne plus signaler comme modifié un texte identique ([#8](https://github.com/vincentlauriat/marcel/issues/8)).
- [ ] Faire relire les textes portugais et chinois ([#9](https://github.com/vincentlauriat/marcel/issues/9)).
- [ ] Afficher la salle de contrôle dans l'application Desktop ([#18](https://github.com/vincentlauriat/marcel/issues/18)).
- [ ] Suivre les consignes quand l'application Desktop n'a pas `Glob` ([#16](https://github.com/vincentlauriat/marcel/issues/16)).
- [ ] Finir sur un bilan clair après des corrections ([#17](https://github.com/vincentlauriat/marcel/issues/17)).

## Équipe et construction

Détail dans [#10](https://github.com/vincentlauriat/marcel/issues/10).

- [ ] Transformer le plan en graphe de tâches, montré dans la salle de contrôle.
- [ ] Présenter l'équipe : qui construit, qui teste, qui relit.
- [ ] Écrire les tests d'après les spécifications, sans lire le code.
- [ ] N'accepter une tâche que si ses tests passent et si la relecture n'a rien de bloquant.
- [ ] Enregistrer un commit par tâche acceptée, et faire le point avec l'utilisateur à chaque étape.
- [ ] S'arrêter après deux corrections sans succès, et expliquer simplement le problème.
- [ ] Proposer une fois la liste des commandes autorisées, et l'expliquer.
- [ ] Reprendre dans une nouvelle session là où la précédente s'est arrêtée.
- [ ] Suivre une fonction jusqu'à son code et à sa preuve dans le livre.

## Mise en ligne

Détail dans [#11](https://github.com/vincentlauriat/marcel/issues/11).

- [ ] Livrer une première recette web éprouvée : technologie, base de données et hébergement.
- [ ] Guider la création des comptes, faite par l'utilisateur.
- [ ] Laisser l'utilisateur saisir les secrets lui-même : Marcel ne les lit jamais.
- [ ] Demander un accord avant toute action qui coûte de l'argent ou publie quelque chose.
- [ ] Vérifier l'adresse en ligne avant d'annoncer que c'est fini.
- [ ] Terminer par ce qui a été appris, et comment continuer seul.

## Après la mise en ligne

Détail dans [#12](https://github.com/vincentlauriat/marcel/issues/12).

- [ ] Construire avec d'autres technologies que les recettes fournies.
- [ ] Construire des applications natives, qui tournent sur l'ordinateur ou le téléphone de l'utilisateur.
- [ ] Construire dans un projet existant.

## Ce qui ne changera pas

- Rien à installer en plus de Claude Code et de Python 3.
- La salle de contrôle ne montre comme un fait que ce qui s'est vraiment passé.
- Marcel ne lit jamais un secret, et demande avant de dépenser ou de publier.
- Les documents restent de simples fichiers Markdown : on peut continuer sans Marcel.
